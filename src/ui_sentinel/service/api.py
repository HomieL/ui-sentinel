"""HTTP API: submit a check, read its status/verdict, health, metrics.

  POST /api/checks        CheckSubmission JSON -> 202 (new job) or 200 (same job already exists)
  GET  /api/checks/{id}   job status, attempts, error, result
  GET  /healthz           database reachable?
  GET  /metrics           jobs by status, submit-to-verdict p50/p95

If UI_SENTINEL_API_TOKEN is set, every /api and /metrics request needs
`Authorization: Bearer <token>`.
"""

from __future__ import annotations

import hmac
import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager

import procrastinate
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from procrastinate import exceptions as procrastinate_exceptions
from psycopg_pool import ConnectionPool

from ui_sentinel.service import db
from ui_sentinel.service.submission import CheckSubmission
from ui_sentinel.service.worker import TASK_NAME, lock_for

log = logging.getLogger(__name__)


def create_api(database_url: str, queue: procrastinate.App, api_token: str | None = None) -> FastAPI:
    pool = ConnectionPool(database_url, min_size=1, max_size=10, open=False, kwargs={"autocommit": True})

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Step 1: open the DB pool and the queue connection once per process.
        pool.open(wait=True)
        with queue.open():
            yield
        pool.close()

    api = FastAPI(title="UI Sentinel", lifespan=lifespan)

    def require_token(authorization: str | None = Header(default=None)) -> None:
        if api_token is None:
            return
        expected = f"Bearer {api_token}"
        # Constant-time comparison: response time must not reveal how much of the token matched.
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise HTTPException(status_code=401, detail="missing or invalid token")

    def connection() -> Iterator:
        with pool.connection() as conn:
            yield conn

    @api.post("/api/checks", dependencies=[Depends(require_token)])
    def submit(submission: CheckSubmission, conn=Depends(connection)) -> JSONResponse:
        key = submission.idempotency_key()
        # Step 2: the database decides whether this is a new job (ADR 0004, decision 2).
        row, created = db.insert_or_get_job(conn, key, submission.repo, submission.pr_number, submission.head_sha,
                                            submission.model_dump(mode="json"))
        if created:
            # Step 3: queue it. One waiting job per key; one running check per PR.
            try:
                queue.configure_task(TASK_NAME, queueing_lock=key,
                                     lock=lock_for(submission.repo, submission.pr_number)).defer(job_id=row["id"])
            except procrastinate_exceptions.AlreadyEnqueued:
                pass  # the queue already holds this exact job; nothing to add
            except Exception as error:  # noqa: BLE001
                # Compensation: without this, the row would sit "queued" forever with no task behind it.
                db.delete_job(conn, row["id"])
                log.exception("could not queue job %s", row["id"])
                raise HTTPException(status_code=503, detail="queue unavailable, please retry") from error
        return JSONResponse(status_code=202 if created else 200, content={
            "job_id": row["id"], "status": row["status"], "created": created,
            "url": f"/api/checks/{row['id']}",
        })

    @api.get("/api/checks/{job_id}", dependencies=[Depends(require_token)])
    def status(job_id: int, conn=Depends(connection)) -> dict:
        row = db.get_job(conn, job_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such job")
        return {
            "job_id": row["id"], "repo": row["repo"], "pr_number": row["pr_number"], "head_sha": row["head_sha"],
            "status": row["status"], "attempts": row["attempts"], "error": row["error"], "result": row["result"],
            "created_at": row["created_at"].isoformat(),
            "finished_at": row["finished_at"].isoformat() if row["finished_at"] else None,
        }

    @api.get("/healthz")
    def health() -> JSONResponse:
        try:
            with pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
        except Exception:  # noqa: BLE001
            return JSONResponse(status_code=503, content={"ok": False})
        return JSONResponse(content={"ok": True})

    @api.get("/metrics", dependencies=[Depends(require_token)])
    def metrics(conn=Depends(connection)) -> dict:
        return db.stats(conn)

    return api

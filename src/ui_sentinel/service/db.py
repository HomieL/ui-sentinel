"""The check_jobs table and every query the service runs on it. Plain SQL, no ORM.

One row per check job. Status moves queued -> running -> succeeded | failed;
a retry moves running -> queued -> running again. Every state change is a
single UPDATE guarded by the expected current state, so a late or duplicate
writer cannot move a job backwards (e.g. a retry cannot "un-finish" a job).
"""

from __future__ import annotations

import json
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row

SCHEMA = """
CREATE TABLE IF NOT EXISTS check_jobs (
    id                  BIGSERIAL PRIMARY KEY,
    idempotency_key     TEXT NOT NULL UNIQUE,
    repo                TEXT NOT NULL,
    pr_number           INTEGER NOT NULL,
    head_sha            TEXT NOT NULL,
    submission          JSONB NOT NULL,
    status              TEXT NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    attempts            INTEGER NOT NULL DEFAULT 0,
    error               TEXT,
    result              JSONB,
    github_check_run_id BIGINT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at          TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS check_jobs_pr ON check_jobs (repo, pr_number);
"""


def apply_schema(conn: Connection) -> None:
    conn.execute(SCHEMA)


def insert_or_get_job(conn: Connection, key: str, repo: str, pr_number: int, head_sha: str,
                      submission: dict) -> tuple[dict, bool]:
    """Create the job, or return the existing one with the same key. Returns (row, created).

    Safe under concurrency: the UNIQUE constraint decides the winner; the
    loser's INSERT does nothing and it reads the winner's row.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """INSERT INTO check_jobs (idempotency_key, repo, pr_number, head_sha, submission)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (idempotency_key) DO NOTHING
               RETURNING *""",
            (key, repo, pr_number, head_sha, json.dumps(submission)),
        )
        row = cur.fetchone()
        if row is not None:
            return row, True
        cur.execute("SELECT * FROM check_jobs WHERE idempotency_key = %s", (key,))
        return cur.fetchone(), False


def delete_job(conn: Connection, job_id: int) -> None:
    """Compensation when a job row was created but could not be queued (see api.submit)."""
    conn.execute("DELETE FROM check_jobs WHERE id = %s AND status = 'queued'", (job_id,))


def get_job(conn: Connection, job_id: int) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM check_jobs WHERE id = %s", (job_id,))
        return cur.fetchone()


def mark_running(conn: Connection, job_id: int) -> dict | None:
    """Claim the job for an attempt. None if it is already finished (or unknown): nothing to do."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """UPDATE check_jobs
               SET status = 'running', attempts = attempts + 1, started_at = now(), error = NULL
               WHERE id = %s AND status IN ('queued', 'running')
               RETURNING *""",
            (job_id,),
        )
        return cur.fetchone()


def mark_retrying(conn: Connection, job_id: int, error: str) -> None:
    conn.execute("UPDATE check_jobs SET status = 'queued', error = %s WHERE id = %s AND status = 'running'",
                 (error, job_id))


def mark_succeeded(conn: Connection, job_id: int, result: dict) -> None:
    conn.execute(
        """UPDATE check_jobs SET status = 'succeeded', result = %s, finished_at = now(), error = NULL
           WHERE id = %s AND status = 'running'""",
        (json.dumps(result), job_id),
    )


def mark_failed(conn: Connection, job_id: int, error: str) -> None:
    conn.execute(
        """UPDATE check_jobs SET status = 'failed', error = %s, finished_at = now()
           WHERE id = %s AND status IN ('queued', 'running')""",
        (error, job_id),
    )


def claim_check_run_id(conn: Connection, job_id: int, check_run_id: int) -> int:
    """Store the GitHub check run id unless one is already stored; return the stored id.

    If two reporters race to create a check run, only the first id is kept and
    both use it from then on.
    """
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE check_jobs SET github_check_run_id = %s
               WHERE id = %s AND github_check_run_id IS NULL
               RETURNING github_check_run_id""",
            (check_run_id, job_id),
        )
        row = cur.fetchone()
        if row is not None:
            return row[0]
        cur.execute("SELECT github_check_run_id FROM check_jobs WHERE id = %s", (job_id,))
        return cur.fetchone()[0]


def stats(conn: Connection) -> dict[str, Any]:
    """Job counts by status, and submit-to-finish latency percentiles of succeeded jobs (seconds)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT status, count(*) AS n FROM check_jobs GROUP BY status")
        counts = {row["status"]: row["n"] for row in cur.fetchall()}
        cur.execute(
            """SELECT count(*) AS n,
                      percentile_cont(0.5)  WITHIN GROUP (ORDER BY extract(epoch FROM finished_at - created_at)) AS p50,
                      percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM finished_at - created_at)) AS p95
               FROM check_jobs WHERE status = 'succeeded'"""
        )
        latency = cur.fetchone()
    return {"jobs_by_status": counts, "succeeded_latency_seconds": {
        "count": latency["n"], "p50": latency["p50"], "p95": latency["p95"]}}

"""The queued task: run one check job, with retries for infrastructure errors only.

Two counters must agree on when to give up: Procrastinate's retry strategy
and our job row's `attempts`. MAX_ATTEMPTS is the total number of runs (first
one included); see create_app for how it maps onto Procrastinate's setting.

A worker that dies mid-job (OOM kill, node lost, `docker kill`) cannot raise
anything, so a periodic sweep finds its jobs by missed heartbeats and puts
them back on the queue. A crash uses up an attempt like any retryable error,
in both counters, so a page that crashes every worker fails after
MAX_ATTEMPTS runs instead of looping forever.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import procrastinate
import psycopg
from playwright.sync_api import Error as PlaywrightError

from ui_sentinel.render import PageNotStableError
from ui_sentinel.service import db
from ui_sentinel.service.reporter import NullReporter, Reporter
from ui_sentinel.service.submission import CheckSubmission

log = logging.getLogger(__name__)

TASK_NAME = "run_check_job"
SWEEP_TASK_NAME = "retry_stalled_jobs"
MAX_ATTEMPTS = 3
# How often the sweep runs (6-field cron: the last field is seconds) and how long a
# worker may miss heartbeats before its jobs count as stalled. Workers send a
# heartbeat every 10 s (Procrastinate's default), so 30 s = three missed beats.
SWEEP_CRON = "* * * * * */15"
STALLED_AFTER_SECONDS = 30
# Transient infrastructure failures: worth another attempt. Everything else
# (bad input, a code bug, a refused compile) fails the job immediately.
RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    PlaywrightError, PageNotStableError, TimeoutError, ConnectionError,
)


@dataclass
class Services:
    """What a job needs from the outside world; replaced by fakes in tests."""

    database_url: str
    runner: Callable[[CheckSubmission, int], dict]       # (submission, job id) -> result dict
    reporter: Reporter = field(default_factory=NullReporter)
    max_attempts: int = MAX_ATTEMPTS
    # Base of the exponential backoff between attempts (seconds). Tests set 0 to retry immediately.
    retry_wait_seconds: int = 2


class WorkerDiedTooOftenError(Exception):
    """The job's worker died on every allowed attempt. Not retryable: retrying would loop."""


def lock_for(repo: str, pr_number: int) -> str:
    """One check per PR at a time (ADR 0004, decision 1)."""
    return f"pr:{repo.lower()}#{pr_number}"


def summarize_result(result: dict) -> tuple[str, str]:
    counts = result["counts"]
    title = (f"{counts.get('regression', 0)} regression(s), {counts.get('incomplete', 0)} incomplete, "
             f"{counts.get('intended', 0)} intended")
    lines = [f"**{title}**", ""]
    for page in result["pages"]:
        lines.append(f"### `{page['page']}`")
        problems = [v for v in page["verdicts"] if v["label"] in ("regression", "incomplete")]
        lines += [f"- **{v['label']}** [{v['viewport']}] {v['summary']}" for v in problems] or ["- no problems"]
        lines.append("")
    return title, "\n".join(lines)


def execute_job(job_id: int, services: Services) -> None:
    """Run one attempt of a job. Raises (so Procrastinate retries) only for retryable errors with attempts left."""
    with psycopg.connect(services.database_url, autocommit=True) as conn:
        # Step 1: claim the attempt. None = already finished or unknown: a duplicate delivery, nothing to do.
        job = db.mark_running(conn, job_id)
        if job is None:
            log.info("job %s already finished or unknown; skipping", job_id)
            return
        # Step 1b: more runs than allowed means earlier attempts died with their
        # worker (re-delivered by the stalled-job sweep, see retry_stalled_jobs).
        if job["attempts"] > services.max_attempts:
            message = f"worker stopped responding during all {services.max_attempts} attempts"
            db.mark_failed(conn, job_id, message)
            services.reporter.report(conn, job, "completed", "failure", "Check could not run", message)
            raise WorkerDiedTooOftenError(message)
        services.reporter.report(conn, job, "in_progress", None, "Checking…", "UI Sentinel is checking this PR.")
        submission = CheckSubmission.model_validate(job["submission"])

        # Step 2: run the check.
        try:
            result = services.runner(submission, job_id)
        except RETRYABLE_EXCEPTIONS as error:
            message = f"{type(error).__name__}: {error}"
            if job["attempts"] < services.max_attempts:
                db.mark_retrying(conn, job_id, message)
                log.warning("job %s attempt %s failed, will retry: %s", job_id, job["attempts"], message)
                raise
            db.mark_failed(conn, job_id, f"gave up after {job['attempts']} attempts: {message}")
            services.reporter.report(conn, job, "completed", "failure", "Check could not run", message)
            raise
        except Exception as error:  # noqa: BLE001 - non-retryable: fail the job, record why, don't retry
            message = f"{type(error).__name__}: {error}"
            db.mark_failed(conn, job_id, message)
            services.reporter.report(conn, job, "completed", "failure", "Check could not run", message)
            raise

        # Step 3: success (of the CHECK; the PR itself may well have problems).
        db.mark_succeeded(conn, job_id, result)
        title, summary = summarize_result(result)
        services.reporter.report(conn, job, "completed", result["conclusion"], title, summary)


async def retry_stalled_jobs(app: procrastinate.App, database_url: str,
                             stalled_after_seconds: float = STALLED_AFTER_SECONDS) -> list[int]:
    """Put check jobs whose worker stopped sending heartbeats back on the queue.

    Returns our job ids that were re-queued. The sweep task runs under a lock, so
    sweeps never overlap; retry_job also only moves a job that is still 'doing'.
    """
    # Step 1: jobs held by dead workers. Only our check task: the sweep never retries itself.
    stalled = await app.job_manager.get_stalled_jobs(task_name=TASK_NAME,
                                                     seconds_since_heartbeat=stalled_after_seconds)
    requeued = []
    async with await psycopg.AsyncConnection.connect(database_url, autocommit=True) as conn:
        for queue_job in stalled:
            job_id = queue_job.task_kwargs["job_id"]
            # Step 2: our row first, so GET /api/checks/{id} stops claiming it is running.
            # (In this order a worker that picks the job up right after Step 3 moves the
            # row to 'running' and nothing overwrites it back.)
            await conn.execute(
                "UPDATE check_jobs SET status = 'queued', error = %s WHERE id = %s AND status = 'running'",
                (f"worker stopped responding; re-queued (queue job {queue_job.id})", job_id))
            # Step 3: back to 'todo' in the queue. Procrastinate adds 1 to its attempt
            # count here, matching the run our job row already counted (Step 1 of execute_job).
            await app.job_manager.retry_job(queue_job)
            log.warning("re-queued job %s: its worker stopped sending heartbeats", job_id)
            requeued.append(job_id)
    return requeued


def create_app(connector: Any, services: Services) -> procrastinate.App:
    """The Procrastinate app with our tasks registered, bound to `services`."""
    app = procrastinate.App(connector=connector)

    @app.task(
        name=TASK_NAME,
        retry=procrastinate.RetryStrategy(
            # Procrastinate's max_attempts counts RETRIES (attempts after the first), so
            # max_attempts=N means N+1 runs. Ours counts total runs. Passing N-1 keeps both
            # giving up on the same run. (A test caught the off-by-one: the queue ran a 4th
            # time, found the row failed, and recorded the job as 'succeeded'.)
            max_attempts=services.max_attempts - 1,
            exponential_wait=services.retry_wait_seconds,
            retry_exceptions=set(RETRYABLE_EXCEPTIONS),
        ),
    )
    def run_check_job(job_id: int) -> None:
        execute_job(job_id, services)

    # Every worker schedules the sweep (Procrastinate defers each tick once). queueing_lock:
    # at most one sweep waiting; lock: at most one running, so two sweeps never act on
    # the same stale list (one could re-queue a job another worker just picked up).
    @app.periodic(cron=SWEEP_CRON)
    @app.task(name=SWEEP_TASK_NAME, queueing_lock=SWEEP_TASK_NAME, lock=SWEEP_TASK_NAME)
    async def sweep_stalled_jobs(timestamp: int) -> None:
        await retry_stalled_jobs(app, services.database_url)

    return app


def run_worker(app: procrastinate.App, **worker_options: Any) -> None:
    """Run a Procrastinate worker until it stops (or until the queue is empty with wait=False).

    Windows: psycopg's async mode cannot use the default ProactorEventLoop, so
    the worker's loop is a SelectorEventLoop. Only this loop is changed, not the
    global policy: Playwright, running inside each job's thread, creates its own
    loop and needs the default (Proactor) one on Windows to start the browser.
    """
    if sys.platform == "win32":
        async def main() -> None:
            # run_worker_async (unlike sync run_worker) does not open the app itself.
            async with app.open_async():
                await app.run_worker_async(**worker_options)

        asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
    else:
        app.run_worker(**worker_options)


def default_runner(artifacts_dir: Path, cache_dir: Path) -> Callable[[CheckSubmission, int], dict]:
    """The real runner: ui_sentinel.check.run_check for every page, in a browser owned by this job."""

    def run(submission: CheckSubmission, job_id: int) -> dict:
        from playwright.sync_api import sync_playwright

        from ui_sentinel.check import run_check
        from ui_sentinel.render import RenderOptions

        options = RenderOptions(allowed_hosts=submission.allowed_hosts())
        pages, totals, llm_calls = [], {}, 0
        # One browser per job: jobs run in parallel threads, and a Playwright sync
        # instance must stay on the thread that created it.
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                for index, page in enumerate(submission.pages):
                    run = run_check(submission.base_url + page, submission.head_url + page, submission.intent,
                                    artifacts_dir / str(job_id) / f"page-{index}", cache_dir=cache_dir,
                                    checklist=submission.checklist, options=options, browser=browser)
                    verdicts = [{"label": v.label, "viewport": v.viewport_name, "summary": v.summary}
                                for v in run.verdicts]
                    counts: dict[str, int] = {}
                    for v in verdicts:
                        counts[v["label"]] = counts.get(v["label"], 0) + 1
                        totals[v["label"]] = totals.get(v["label"], 0) + 1
                    llm_calls += run.llm_calls
                    pages.append({"page": page, "counts": counts, "verdicts": verdicts, "llm_calls": run.llm_calls})
            finally:
                browser.close()
        failed = totals.get("regression", 0) or totals.get("incomplete", 0)
        return {"conclusion": "failure" if failed else "success", "counts": totals, "pages": pages,
                "llm_calls": llm_calls}

    return run

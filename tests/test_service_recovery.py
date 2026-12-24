"""Stalled-job recovery: a worker that dies mid-job (no exception, no cleanup).

Real PostgreSQL for both our rows and the queue: the in-memory test queue has no
worker heartbeats. A "dead worker" is simulated exactly as the database sees one:
a registered worker that fetched a job and then stopped sending heartbeats.
The Docker chaos test (tests/e2e/test_docker_deploy.py) kills a real container.
"""

import asyncio

import procrastinate
import psycopg
import pytest

from ui_sentinel.service import db
from ui_sentinel.service.submission import CheckSubmission
from ui_sentinel.service.worker import (
    STALLED_AFTER_SECONDS, TASK_NAME, Services, create_app, lock_for, retry_stalled_jobs, run_worker,
)

pytestmark = pytest.mark.db

SUBMISSION = CheckSubmission(repo="HomieL/trace-run", pr_number=9, head_sha="abcdef9", base_url="http://127.0.0.1:1",
                             head_url="http://127.0.0.1:2", intent="Make it blue")
RESULT = {"conclusion": "success", "counts": {}, "pages": [], "llm_calls": 0}


class CountingRunner:
    def __init__(self):
        self.calls = 0

    def __call__(self, submission, job_id):
        self.calls += 1
        return RESULT


def run_async(coroutine_function):
    # psycopg's async mode needs a selector event loop (the default on Windows is Proactor).
    return asyncio.run(coroutine_function(), loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture
def setup(postgres_url):
    """A database with both schemas, one deferred check job, and an app bound to a counting runner."""
    runner = CountingRunner()
    services = Services(database_url=postgres_url, runner=runner, retry_wait_seconds=0)
    app = create_app(procrastinate.PsycopgConnector(conninfo=postgres_url), services)
    with psycopg.connect(postgres_url, autocommit=True) as conn:
        db.apply_schema(conn)
        row, _ = db.insert_or_get_job(conn, SUBMISSION.idempotency_key(), SUBMISSION.repo, SUBMISSION.pr_number,
                                      SUBMISSION.head_sha, SUBMISSION.model_dump())
    job_id = row["id"]

    async def defer():
        async with app.open_async():
            await app.schema_manager.apply_schema_async()
            await app.configure_task(TASK_NAME, lock=lock_for(SUBMISSION.repo, SUBMISSION.pr_number)).defer_async(
                job_id=job_id)

    run_async(defer)
    return app, postgres_url, job_id, runner


def worker_takes_job_then_dies(app, database_url, heartbeat_age_seconds=STALLED_AFTER_SECONDS + 60):
    """What a crash looks like in the database: job 'doing', row 'running', heartbeat old."""
    async def go():
        async with app.open_async():
            worker_id = await app.job_manager.register_worker()
            queue_job = await app.job_manager.fetch_job(queues=None, worker_id=worker_id)
            assert queue_job is not None, "no job to take"
            return worker_id
    worker_id = run_async(go)
    with psycopg.connect(database_url, autocommit=True) as conn:
        # The attempt had started (Step 1 of execute_job) when the worker died.
        job_id = conn.execute("SELECT (args->>'job_id')::int FROM procrastinate_jobs WHERE status = 'doing'").fetchone()[0]
        db.mark_running(conn, job_id)
        conn.execute("UPDATE procrastinate_workers SET last_heartbeat = now() - make_interval(secs => %s) WHERE id = %s",
                     (heartbeat_age_seconds, worker_id))


def sweep(app, database_url):
    async def go():
        async with app.open_async():
            return await retry_stalled_jobs(app, database_url)
    return run_async(go)


def states(database_url, job_id):
    with psycopg.connect(database_url) as conn:
        ours = conn.execute("SELECT status, attempts, error FROM check_jobs WHERE id = %s", (job_id,)).fetchone()
        queue = conn.execute("SELECT status::text, attempts FROM procrastinate_jobs WHERE task_name = %s",
                             (TASK_NAME,)).fetchone()
    return ours, queue


def drain(app):
    run_worker(app, wait=False, install_signal_handlers=False, listen_notify=False, queues=["default"])


def test_job_of_a_dead_worker_is_requeued_and_then_finishes(setup):
    app, database_url, job_id, runner = setup
    worker_takes_job_then_dies(app, database_url)

    # Step 1: the sweep finds it and puts it back; our row stops saying 'running'.
    assert sweep(app, database_url) == [job_id]
    (status, attempts, error), (queue_status, queue_attempts) = states(database_url, job_id)
    assert (status, attempts) == ("queued", 1)
    assert "stopped responding" in error
    assert (queue_status, queue_attempts) == ("todo", 1)   # both counters count the lost run

    # Step 2: a healthy worker runs it to completion.
    drain(app)
    (status, attempts, _), (queue_status, queue_attempts) = states(database_url, job_id)
    assert (status, attempts, queue_status, queue_attempts) == ("succeeded", 2, "succeeded", 2)
    assert runner.calls == 1


def test_job_of_a_live_worker_is_left_alone(setup):
    app, database_url, job_id, _ = setup
    # Heartbeat 5 s old: well within the 30 s allowance. This worker is just busy.
    worker_takes_job_then_dies(app, database_url, heartbeat_age_seconds=5)
    assert sweep(app, database_url) == []
    (status, _, _), (queue_status, _) = states(database_url, job_id)
    assert (status, queue_status) == ("running", "doing")


def test_second_sweep_is_a_no_op(setup):
    app, database_url, job_id, _ = setup
    worker_takes_job_then_dies(app, database_url)
    assert sweep(app, database_url) == [job_id]
    assert sweep(app, database_url) == []
    _, (_, queue_attempts) = states(database_url, job_id)
    assert queue_attempts == 1


def test_a_job_that_kills_every_worker_fails_after_max_attempts(setup):
    app, database_url, job_id, runner = setup
    # Step 1: three runs, each dies with its worker (e.g. the page makes Chromium run out of memory).
    for _ in range(3):
        worker_takes_job_then_dies(app, database_url)
        assert sweep(app, database_url) == [job_id]

    # Step 2: the 4th delivery is refused instead of run: no infinite crash loop.
    drain(app)
    (status, attempts, error), (queue_status, queue_attempts) = states(database_url, job_id)
    assert status == "failed" and "all 3 attempts" in error
    assert queue_status == "failed"          # the queue agrees: not 'succeeded', not retried again
    assert runner.calls == 0                 # the page was never rendered a 4th time
    # Both counters count runs, the refused 4th delivery included: they agree exactly.
    assert (attempts, queue_attempts) == (4, 4)


def test_the_sweep_is_registered_as_a_periodic_task(setup):
    app, *_ = setup
    periodic = [task.task.name for task in app.periodic_registry.periodic_tasks.values()]
    assert periodic == ["retry_stalled_jobs"]

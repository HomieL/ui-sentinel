"""worker.py and reporter.py: real PostgreSQL for job rows, Procrastinate's InMemoryConnector for the queue.

The runner (the browser part) is a fake here; the e2e test uses the real one.
"""

from types import SimpleNamespace

import psycopg
import pytest
from procrastinate import testing

from ui_sentinel.service import db
from ui_sentinel.service.reporter import GitHubCheckRunReporter
from ui_sentinel.service.submission import CheckSubmission
from ui_sentinel.service.worker import TASK_NAME, Services, create_app, execute_job, lock_for

pytestmark = pytest.mark.db

SUBMISSION = CheckSubmission(repo="HomieL/trace-run", pr_number=7, head_sha="abcdef1", base_url="http://127.0.0.1:1",
                             head_url="http://127.0.0.1:2", intent="Make it blue")
RESULT = {"conclusion": "failure", "counts": {"regression": 1, "intended": 2},
          "pages": [{"page": "/", "counts": {}, "llm_calls": 0,
                     "verdicts": [{"label": "regression", "viewport": "mobile", "summary": "text_truncated testid=price"}]}],
          "llm_calls": 0}


class RecordingReporter:
    def __init__(self):
        self.reports = []

    def report(self, conn, job, status, conclusion, title, summary):
        self.reports.append((status, conclusion, title))


class ScriptedRunner:
    """Raises the scripted exceptions in order, then returns RESULT."""

    def __init__(self, *failures):
        self.failures = list(failures)
        self.calls = 0

    def __call__(self, submission, job_id):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return RESULT


@pytest.fixture
def database(postgres_url):
    with psycopg.connect(postgres_url, autocommit=True) as conn:
        db.apply_schema(conn)
    return postgres_url


def new_job(database_url):
    with psycopg.connect(database_url, autocommit=True) as conn:
        row, _ = db.insert_or_get_job(conn, SUBMISSION.idempotency_key(), SUBMISSION.repo, SUBMISSION.pr_number,
                                      SUBMISSION.head_sha, SUBMISSION.model_dump())
        return row["id"]


def job_row(database_url, job_id):
    with psycopg.connect(database_url, autocommit=True) as conn:
        return db.get_job(conn, job_id)


def run_through_queue(database_url, runner, reporter=None):
    """Defer the job on an in-memory Procrastinate queue and let a worker drain it (retries included)."""
    services = Services(database_url=database_url, runner=runner, reporter=reporter or RecordingReporter(),
                        retry_wait_seconds=0)
    connector = testing.InMemoryConnector()
    app = create_app(connector, services)
    job_id = new_job(database_url)
    with app.open():
        app.configure_task(TASK_NAME, lock=lock_for(SUBMISSION.repo, SUBMISSION.pr_number)).defer(job_id=job_id)
        app.run_worker(wait=False, install_signal_handlers=False, listen_notify=False)
    # Procrastinate's own view, for counter checks. Only check jobs: the worker also defers the periodic sweep.
    services.queue_jobs = [job for job in connector.jobs.values() if job["task_name"] == TASK_NAME]
    return job_id, services


def test_successful_job_stores_the_result_and_reports_progress_then_conclusion(database):
    runner, reporter = ScriptedRunner(), RecordingReporter()
    job_id, _ = run_through_queue(database, runner, reporter)
    row = job_row(database, job_id)
    assert (row["status"], row["attempts"], row["result"]) == ("succeeded", 1, RESULT)
    assert [r[:2] for r in reporter.reports] == [("in_progress", None), ("completed", "failure")]
    assert reporter.reports[-1][2] == "1 regression(s), 0 incomplete, 2 intended"


def test_transient_errors_are_retried_and_the_counters_agree(database):
    runner = ScriptedRunner(TimeoutError("slow preview"), ConnectionError("reset"))
    job_id, services = run_through_queue(database, runner)
    row = job_row(database, job_id)
    assert runner.calls == 3
    assert (row["status"], row["attempts"], row["error"]) == ("succeeded", 3, None)
    [queue_job] = services.queue_jobs
    # The queue row's `attempts` counts RUNS (3), even though the RetryStrategy setting counts retries.
    assert (queue_job["status"], queue_job["attempts"]) == ("succeeded", 3)


def test_gives_up_after_max_attempts_with_a_clear_error(database):
    runner = ScriptedRunner(TimeoutError("a"), TimeoutError("b"), TimeoutError("c"), TimeoutError("never reached"))
    reporter = RecordingReporter()
    job_id, services = run_through_queue(database, runner, reporter)
    row = job_row(database, job_id)
    assert runner.calls == 3
    assert row["status"] == "failed" and row["attempts"] == 3
    assert row["error"].startswith("gave up after 3 attempts: TimeoutError")
    assert reporter.reports[-1][:2] == ("completed", "failure")
    # The queue must agree: it stopped after the same 3 attempts. (runner.calls alone can't show
    # this: a 4th queue attempt would find the row already failed and skip the runner.)
    [queue_job] = services.queue_jobs
    assert (queue_job["status"], queue_job["attempts"]) == ("failed", 3)


def test_non_transient_errors_are_not_retried(database):
    runner = ScriptedRunner(ValueError("bad checklist"))
    job_id, _ = run_through_queue(database, runner)
    row = job_row(database, job_id)
    assert runner.calls == 1
    assert (row["status"], row["error"]) == ("failed", "ValueError: bad checklist")


def test_a_duplicate_delivery_of_a_finished_job_does_nothing(database):
    runner = ScriptedRunner()
    job_id, services = run_through_queue(database, runner)
    execute_job(job_id, services)            # delivered again, e.g. after a worker restart
    assert runner.calls == 1
    assert job_row(database, job_id)["attempts"] == 1


# ---------- GitHub reporter ----------

class FakeChecks:
    def __init__(self, fail=False):
        self.created, self.updated, self.fail, self._next_id = [], [], fail, 1000

    def create(self, owner, repo, data):
        if self.fail:
            raise RuntimeError("GitHub is down")
        self._next_id += 1
        self.created.append((owner, repo, data))
        return SimpleNamespace(parsed_data=SimpleNamespace(id=self._next_id))

    def update(self, owner, repo, check_run_id, data):
        self.updated.append((owner, repo, check_run_id, data))


def fake_client(checks):
    return lambda owner, repo: SimpleNamespace(rest=SimpleNamespace(checks=checks))


def test_reporter_creates_once_then_updates_the_same_check_run(database):
    checks = FakeChecks()
    reporter = GitHubCheckRunReporter(fake_client(checks))
    job_id = new_job(database)
    with psycopg.connect(database, autocommit=True) as conn:
        job = db.get_job(conn, job_id)
        reporter.report(conn, job, "in_progress", None, "Checking", "…")
        reporter.report(conn, job, "completed", "success", "0 regressions", "all good")
        stored = db.get_job(conn, job_id)["github_check_run_id"]
    [(owner, repo, created)] = checks.created
    assert (owner, repo) == ("HomieL", "trace-run")
    assert created["head_sha"] == "abcdef1" and created["external_id"] == str(job_id)
    assert created["status"] == "in_progress" and "conclusion" not in created
    [(_, _, updated_id, updated)] = checks.updated
    assert updated_id == stored == 1001
    assert (updated["status"], updated["conclusion"]) == ("completed", "success")


def test_reporter_that_loses_a_creation_race_updates_the_winner(database):
    checks = FakeChecks()
    reporter = GitHubCheckRunReporter(fake_client(checks))
    job_id = new_job(database)
    with psycopg.connect(database, autocommit=True) as conn:
        db.claim_check_run_id(conn, job_id, 555)       # another reporter got there first
        stale_job = {**db.get_job(conn, job_id), "github_check_run_id": None}   # our copy predates that
        reporter.report(conn, stale_job, "in_progress", None, "Checking", "…")
    assert [u[2] for u in checks.updated] == [555]
    assert stale_job["github_check_run_id"] == 555


def test_reporter_failures_never_fail_the_job(database):
    reporter = GitHubCheckRunReporter(fake_client(FakeChecks(fail=True)))
    job_id, _ = run_through_queue(database, ScriptedRunner(), reporter)
    assert job_row(database, job_id)["status"] == "succeeded"


def test_long_summaries_are_truncated_to_githubs_limit(database):
    checks = FakeChecks()
    reporter = GitHubCheckRunReporter(fake_client(checks))
    job_id = new_job(database)
    with psycopg.connect(database, autocommit=True) as conn:
        reporter.report(conn, db.get_job(conn, job_id), "completed", "failure", "t" * 300, "x" * 70_000)
    output = checks.created[0][2]["output"]
    assert len(output["summary"]) == 65_535 and output["summary"].endswith("(truncated)")
    assert len(output["title"]) == 255

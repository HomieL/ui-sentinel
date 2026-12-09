"""api.py with FastAPI's TestClient, a real PostgreSQL, and an in-memory Procrastinate queue."""

import psycopg
import pytest
from fastapi.testclient import TestClient
from procrastinate import testing

from ui_sentinel.service import db
from ui_sentinel.service.api import create_api
from ui_sentinel.service.worker import TASK_NAME, Services, create_app

pytestmark = pytest.mark.db

BODY = {"repo": "HomieL/trace-run", "pr_number": 7, "head_sha": "abcdef1", "base_url": "http://127.0.0.1:1",
        "head_url": "http://127.0.0.1:2", "intent": "Make it blue", "pages": ["/"]}


@pytest.fixture
def setup(postgres_url):
    with psycopg.connect(postgres_url, autocommit=True) as conn:
        db.apply_schema(conn)
    connector = testing.InMemoryConnector()
    queue = create_app(connector, Services(database_url=postgres_url, runner=lambda s, j: {}))
    return postgres_url, queue, connector


def client(setup, token=None):
    url, queue, _ = setup
    return TestClient(create_api(url, queue, api_token=token))


def test_submit_creates_a_job_and_queues_it_with_both_locks(setup):
    _, _, connector = setup
    with client(setup) as http:
        response = http.post("/api/checks", json=BODY)
        assert response.status_code == 202
        body = response.json()
        assert body["created"] is True and body["status"] == "queued"
        [queued] = connector.jobs.values()
        assert queued["task_name"] == TASK_NAME and queued["args"] == {"job_id": body["job_id"]}
        assert queued["lock"] == "pr:homiel/trace-run#7"
        assert queued["queueing_lock"] and len(queued["queueing_lock"]) == 64   # the idempotency key


def test_identical_resubmission_returns_the_same_job_and_queues_nothing_new(setup):
    _, _, connector = setup
    with client(setup) as http:
        first = http.post("/api/checks", json=BODY).json()
        second = http.post("/api/checks", json=BODY)
        assert second.status_code == 200
        assert second.json()["job_id"] == first["job_id"] and second.json()["created"] is False
        assert len(connector.jobs) == 1
        # A new commit on the same PR is a new job.
        third = http.post("/api/checks", json={**BODY, "head_sha": "1234567"})
        assert third.status_code == 202 and third.json()["job_id"] != first["job_id"]


def test_status_endpoint_and_404(setup):
    with client(setup) as http:
        job_id = http.post("/api/checks", json=BODY).json()["job_id"]
        status = http.get(f"/api/checks/{job_id}").json()
        assert (status["status"], status["attempts"], status["result"]) == ("queued", 0, None)
        assert http.get("/api/checks/999999").status_code == 404


def test_invalid_submission_is_rejected_before_touching_the_database(setup):
    url, _, connector = setup
    with client(setup) as http:
        response = http.post("/api/checks", json={**BODY, "pages": ["https://evil.example/"]})
        assert response.status_code == 422
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM check_jobs").fetchone()[0] == 0
    assert connector.jobs == {}


def test_token_is_required_when_configured(setup):
    with client(setup, token="s3cret") as http:
        assert http.post("/api/checks", json=BODY).status_code == 401
        assert http.post("/api/checks", json=BODY, headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert http.get("/metrics").status_code == 401
        ok = http.post("/api/checks", json=BODY, headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 202
        assert http.get("/healthz").status_code == 200   # health stays open for load balancers


def test_queue_failure_removes_the_row_and_returns_503(setup, monkeypatch):
    url, queue, connector = setup

    class BrokenTask:
        def defer(self, **kwargs):
            raise ConnectionError("queue down")

    # Inject the failure at the public boundary the API uses (configure_task().defer()).
    monkeypatch.setattr(queue, "configure_task", lambda *args, **kwargs: BrokenTask())
    with client(setup) as http:
        response = http.post("/api/checks", json=BODY)
    assert response.status_code == 503
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM check_jobs").fetchone()[0] == 0   # no orphan row


def test_metrics_and_health(setup):
    with client(setup) as http:
        http.post("/api/checks", json=BODY)
        assert http.get("/healthz").json() == {"ok": True}
        metrics = http.get("/metrics").json()
        assert metrics["jobs_by_status"] == {"queued": 1}

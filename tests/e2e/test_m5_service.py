"""End-to-end test for M5: HTTP API -> PostgreSQL queue -> browser workers -> verdict.

Everything real except the deployments: base and head pages are served by
local HTTP servers (standing in for production and preview deployments), and
hand-written checklists replace the LLM (tests/fixtures/checklists).
"""

import functools
import json
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import procrastinate
import psycopg
import pytest
from fastapi.testclient import TestClient

from ui_sentinel.benchmark import build_head, load_sample
from ui_sentinel.service import db
from ui_sentinel.service.api import create_api
from ui_sentinel.service.worker import Services, create_app, default_runner, run_worker

pytestmark = [pytest.mark.e2e, pytest.mark.browser, pytest.mark.db]

REPO = Path(__file__).resolve().parents[2]
SAMPLES = REPO / "benchmark" / "samples"
FIXTURES = REPO / "tests" / "fixtures" / "checklists"


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(directory: Path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(directory)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def deployments(tmp_path):
    """One 'production' site (base) and one 'preview' site per sample (head)."""
    servers, urls = [], {}
    sites = {"base": REPO / "benchmark" / "pages" / "product.html"}
    for name in ("001-buy-blue-price-truncated", "002-clean-buy-blue", "008-incomplete-buy-blue-desktop-only"):
        sample = load_sample(SAMPLES / name)
        sites[name] = build_head(sample)
    for name, page in sites.items():
        site = tmp_path / f"site-{name}"
        site.mkdir()
        shutil.copy(page, site / "index.html")
        server, url = serve(site)
        servers.append(server)
        urls[name] = url
    yield urls
    for server in servers:
        server.shutdown()


@pytest.fixture
def service(postgres_url, tmp_path):
    services = Services(database_url=postgres_url, runner=default_runner(tmp_path / "artifacts", tmp_path / "cache"),
                        retry_wait_seconds=0)
    # Separate queue connections for the API and the worker, as in production (separate processes).
    api_queue = create_app(procrastinate.PsycopgConnector(conninfo=postgres_url), services)
    worker_queue = create_app(procrastinate.PsycopgConnector(conninfo=postgres_url), services)
    with psycopg.connect(postgres_url, autocommit=True) as conn:
        db.apply_schema(conn)
    with api_queue.open():
        api_queue.schema_manager.apply_schema()
    return postgres_url, api_queue, worker_queue


def submission(urls, sample_name, pr_number, checklist_file):
    sample = load_sample(SAMPLES / sample_name)
    return {"repo": "HomieL/demo-shop", "pr_number": pr_number, "head_sha": f"{pr_number:07x}",
            "base_url": urls["base"], "head_url": urls[sample_name], "intent": sample.intent, "pages": ["/"],
            "checklist": json.loads((FIXTURES / checklist_file).read_text(encoding="utf-8"))}


def test_three_prs_are_checked_concurrently_and_resubmission_reuses_the_result(service, deployments):
    database_url, api_queue, worker_queue = service
    prs = {
        "001-buy-blue-price-truncated": (101, "buy-button-blue.json"),
        "002-clean-buy-blue": (102, "buy-button-blue.json"),
        "008-incomplete-buy-blue-desktop-only": (108, "buy-button-blue.json"),
    }
    with TestClient(create_api(database_url, api_queue)) as http:
        # Step 1: submit three PRs over HTTP.
        job_ids = {}
        for name, (pr, checklist) in prs.items():
            response = http.post("/api/checks", json=submission(deployments, name, pr, checklist))
            assert response.status_code == 202, response.text
            job_ids[name] = response.json()["job_id"]

        # Step 2: a worker with 3 parallel slots drains the queue.
        run_worker(worker_queue, wait=False, concurrency=3, install_signal_handlers=False, listen_notify=False)

        # Step 3: every job finished with the expected verdict.
        results = {name: http.get(f"/api/checks/{job_id}").json() for name, job_id in job_ids.items()}
        for name, status in results.items():
            assert status["status"] == "succeeded", (name, status["error"])
        shop_001 = results["001-buy-blue-price-truncated"]["result"]
        assert shop_001["conclusion"] == "failure"
        assert any(v["label"] == "regression" and v["viewport"] == "mobile" and "testid=price" in v["summary"]
                   for v in shop_001["pages"][0]["verdicts"])
        assert results["002-clean-buy-blue"]["result"]["conclusion"] == "success"
        incomplete = [v for v in results["008-incomplete-buy-blue-desktop-only"]["result"]["pages"][0]["verdicts"]
                      if v["label"] == "incomplete"]
        assert {v["viewport"] for v in incomplete} == {"tablet", "mobile"}

        # Step 4: the same PR at the same commit again (e.g. a re-delivered webhook): same job, no new work.
        again = http.post("/api/checks", json=submission(deployments, "001-buy-blue-price-truncated", 101,
                                                         "buy-button-blue.json"))
        assert again.status_code == 200
        assert again.json()["job_id"] == job_ids["001-buy-blue-price-truncated"]
        assert again.json()["status"] == "succeeded"
        with psycopg.connect(database_url) as conn:
            assert conn.execute("SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'run_check_job'"
                                ).fetchone()[0] == 3

        # Step 5: metrics report the three finished jobs with latency percentiles.
        metrics = http.get("/metrics").json()
        assert metrics["jobs_by_status"] == {"succeeded": 3}
        assert metrics["succeeded_latency_seconds"]["count"] == 3
        assert metrics["succeeded_latency_seconds"]["p95"] > 0

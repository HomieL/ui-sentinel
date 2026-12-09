"""Deployment smoke test: the real Docker image and docker-compose stack.

What this adds over tests/e2e/test_m5_service.py: that test runs everything
in one Python process on the developer's machine. This one proves the
*shipped artifact* works: the image builds, init-db creates the schema in a
real postgres:16 container, the API container accepts authenticated
requests, and two worker replicas render pages with the Chromium and fonts
that come with the Playwright base image, as a non-root user. A chaos test
then SIGKILLs the worker container that holds a job and checks that the
other worker recovers it.

Base and head "deployments" are static files served by one extra container
(tests/docker/compose.smoke.yml). Hand-written checklists replace the LLM.
"""

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from ui_sentinel.benchmark import build_head, load_sample

pytestmark = [pytest.mark.e2e, pytest.mark.docker]

REPO = Path(__file__).resolve().parents[2]
SAMPLES = REPO / "benchmark" / "samples"
CHECKLIST = REPO / "tests" / "fixtures" / "checklists" / "buy-button-blue.json"
PORT = 18000                 # not 8000, so a developer's own stack can keep running
TOKEN = "smoke-test-token"
PROJECT = "ui-sentinel-smoke"  # separate compose project: its own containers, network and volumes


def docker_is_running() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def compose(*args: str, env: dict, check: bool = True, timeout: float = 900) -> subprocess.CompletedProcess:
    command = ["docker", "compose", "-p", PROJECT,
               "-f", str(REPO / "docker-compose.yml"), "-f", str(REPO / "tests" / "docker" / "compose.smoke.yml"),
               *args]
    result = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
    if check and result.returncode != 0:
        # Show Docker's own message; CalledProcessError alone hides it.
        raise AssertionError(f"docker compose {' '.join(args)} failed:\n{result.stderr[-3000:]}")
    return result


def wait_until(predicate, timeout_seconds: float, what: str):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(1)
    raise AssertionError(f"timed out after {timeout_seconds}s waiting for {what}")


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    if not docker_is_running():
        pytest.skip("Docker daemon is not running")

    # Step 1: write the sites: /base is "production", one folder per PR is its "preview".
    sites = tmp_path_factory.mktemp("sites")
    pages = {"base": REPO / "benchmark" / "pages" / "product.html"}
    for name in ("001-buy-blue-price-truncated", "002-clean-buy-blue"):
        pages[name] = build_head(load_sample(SAMPLES / name))
    for name, page in pages.items():
        (sites / name).mkdir()
        shutil.copy(page, sites / name / "index.html")

    # Step 2: start the stack. --build so the test always runs the current code.
    # Escape hatch: UI_SENTINEL_SMOKE_NO_BUILD=1 reuses the existing ui-sentinel:local
    # image (for when the base-image registry is unreachable). Only valid if src/
    # has not changed since that image was built.
    env = {**os.environ, "SMOKE_SITES_DIR": str(sites), "UI_SENTINEL_PORT": str(PORT),
           "UI_SENTINEL_API_TOKEN": TOKEN}
    build_flag = "--no-build" if os.environ.get("UI_SENTINEL_SMOKE_NO_BUILD") == "1" else "--build"
    compose("up", "-d", build_flag, env=env)
    try:
        client = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=10,
                              headers={"Authorization": f"Bearer {TOKEN}"})

        def healthy():
            try:
                return client.get("/healthz").status_code == 200
            except httpx.HTTPError:
                return False

        wait_until(healthy, 120, "the API container to answer /healthz")
        yield SimpleNamespace(client=client, env=env)
    finally:
        # Step 3: always show what the containers said, then remove everything (-v: volumes too).
        logs = compose("logs", "--no-color", "--tail", "60", env=env, check=False).stdout
        print(logs)
        compose("down", "-v", "--remove-orphans", env=env, check=False)


def submission(sample_name: str, pr_number: int) -> dict:
    return {
        # A fresh repo name per run: idempotency keys never collide with an earlier run's jobs.
        "repo": f"smoke/run-{uuid.uuid4().hex[:8]}", "pr_number": pr_number, "head_sha": f"{pr_number:07x}",
        "base_url": "http://deployments:8080/base", "head_url": f"http://deployments:8080/{sample_name}",
        "intent": load_sample(SAMPLES / sample_name).intent, "pages": ["/"],
        "checklist": json.loads(CHECKLIST.read_text(encoding="utf-8")),
    }


def test_api_rejects_requests_without_the_token(stack):
    response = httpx.post(f"http://127.0.0.1:{PORT}/api/checks", json=submission("002-clean-buy-blue", 1))
    assert response.status_code == 401


def test_containerized_workers_reach_the_same_verdicts(stack):
    # Step 1: submit a PR with a real regression and a clean PR.
    job_ids = {}
    for name, pr in (("001-buy-blue-price-truncated", 201), ("002-clean-buy-blue", 202)):
        response = stack.client.post("/api/checks", json=submission(name, pr))
        assert response.status_code == 202, response.text
        job_ids[name] = response.json()["job_id"]

    # Step 2: the worker containers pick the jobs up from the Postgres queue.
    def finished():
        results = {name: stack.client.get(f"/api/checks/{job_id}").json() for name, job_id in job_ids.items()}
        return results if all(r["status"] in ("succeeded", "failed") for r in results.values()) else None

    results = wait_until(finished, 300, "both jobs to finish")

    # Step 3: same verdicts as the in-process e2e test (tests/e2e/test_m5_service.py).
    for name, status in results.items():
        assert status["status"] == "succeeded", (name, status["error"])
    regression = results["001-buy-blue-price-truncated"]["result"]
    assert regression["conclusion"] == "failure"
    assert any(v["label"] == "regression" and v["viewport"] == "mobile" and "testid=price" in v["summary"]
               for v in regression["pages"][0]["verdicts"])
    assert results["002-clean-buy-blue"]["result"]["conclusion"] == "success"
    assert results["002-clean-buy-blue"]["result"]["llm_calls"] == 0  # checklist given: no LLM in the loop


def worker_running(job_id: int, env: dict) -> str | None:
    """The id of the worker container that logged starting this job, if any."""
    for container in compose("ps", "-q", "worker", env=env).stdout.split():
        logs = subprocess.run(["docker", "logs", container], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        # Procrastinate logs e.g. "Starting job run_check_job[3](job_id=3)" (logging goes to stderr).
        if "Starting job run_check_job" in logs.stderr and f"(job_id={job_id})" in logs.stderr:
            return container
    return None


def test_killing_the_worker_mid_job_loses_no_work(stack):
    """Chaos: SIGKILL (no exception, no cleanup) the container running a job. The other replica's
    stalled-job sweep must notice the missing heartbeats, re-queue the job, and finish it."""
    client, env = stack.client, stack.env
    try:
        # Step 1: submit, and wait until a worker has actually started the job.
        response = client.post("/api/checks", json=submission("001-buy-blue-price-truncated", 301))
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        victim = wait_until(lambda: worker_running(job_id, env), 60, "a worker to start the job")

        # Step 2: kill it mid-job. The job must not have finished yet, or this proves nothing.
        subprocess.run(["docker", "kill", victim], check=True, capture_output=True)
        killed_at = time.monotonic()
        assert client.get(f"/api/checks/{job_id}").json()["status"] == "running"

        # Step 3: the surviving worker recovers it. Expected: ~30 s (heartbeat allowance)
        # + up to 15 s (sweep period) + one run.
        def done():
            status = client.get(f"/api/checks/{job_id}").json()
            return status if status["status"] in ("succeeded", "failed") else None

        status = wait_until(done, 240, "the surviving worker to recover the job")
        recovery_seconds = time.monotonic() - killed_at
        print(f"\nrecovered {recovery_seconds:.1f}s after the kill")

        # Step 4: one lost run, one successful run, the same verdict as without the crash.
        assert status["status"] == "succeeded", status["error"]
        assert status["attempts"] == 2
        assert status["result"]["conclusion"] == "failure"
        survivor = worker_running(job_id, env)
        assert survivor is not None and survivor != victim
    finally:
        # Bring the killed replica back for whatever runs next.
        compose("up", "-d", "--no-build", env=env, check=False)

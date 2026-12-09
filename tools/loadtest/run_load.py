"""Load test: submit-to-verdict latency (p50/p95) and throughput vs worker concurrency.

Scenario ("burst"): N check jobs are submitted at once through the HTTP API,
then a worker with C parallel slots drains the queue. Each job is the same
real check (sample 001: base vs head page, 3 viewports, hand-written checklist,
no LLM) served by local HTTP servers, with a distinct head SHA so idempotency
does not merge them.

Latency is split into its two parts, read from the job rows:
  queue wait = started_at - created_at   (waiting for a free worker slot)
  processing = finished_at - started_at  (the browser work itself)
  total      = finished_at - created_at

Usage: python tools/loadtest/run_load.py --jobs 12 --concurrency 1 2 4 --out runs/loadtest
Uses an embedded PostgreSQL (pgserver); nothing to set up.
"""

from __future__ import annotations

import argparse
import functools
import json
import platform
import shutil
import statistics
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pgserver
import procrastinate
import psycopg
from fastapi.testclient import TestClient

from ui_sentinel.benchmark import build_head, load_sample
from ui_sentinel.service import db
from ui_sentinel.service.api import create_api
from ui_sentinel.service.worker import Services, create_app, default_runner, run_worker

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "benchmark" / "samples" / "001-buy-blue-price-truncated"
CHECKLIST = REPO / "tests" / "fixtures" / "checklists" / "buy-button-blue.json"


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(page: Path, workdir: Path, name: str):
    site = workdir / name
    site.mkdir()
    shutil.copy(page, site / "index.html")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolation percentile (same definition as PostgreSQL's percentile_cont)."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def run_round(admin_url: str, jobs: int, concurrency: int, base_url: str, head_url: str, workdir: Path) -> dict:
    # Step 1: a fresh database per round, so rounds don't affect each other.
    name = f"load_c{concurrency}_{int(time.time())}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    database_url = admin_url.rpartition("/")[0] + f"/{name}"
    services = Services(database_url=database_url,
                        runner=default_runner(workdir / f"artifacts-{concurrency}", workdir / "cache"))
    api_queue = create_app(procrastinate.PsycopgConnector(conninfo=database_url), services)
    worker_queue = create_app(procrastinate.PsycopgConnector(conninfo=database_url), services)
    with psycopg.connect(database_url, autocommit=True) as conn:
        db.apply_schema(conn)
    with api_queue.open():
        api_queue.schema_manager.apply_schema()

    sample = load_sample(SAMPLE)
    checklist = json.loads(CHECKLIST.read_text(encoding="utf-8"))
    with TestClient(create_api(database_url, api_queue)) as http:
        # Step 2: burst-submit N jobs (distinct head SHAs).
        for index in range(jobs):
            response = http.post("/api/checks", json={
                "repo": "load/test", "pr_number": 1000 + index, "head_sha": f"{index + 1:07x}",
                "base_url": base_url, "head_url": head_url, "intent": sample.intent, "pages": ["/"],
                "checklist": checklist})
            assert response.status_code == 202, response.text
        # Step 3: drain the queue with C parallel slots.
        started = time.perf_counter()
        run_worker(worker_queue, wait=False, concurrency=concurrency, install_signal_handlers=False,
                   listen_notify=False)
        wall = time.perf_counter() - started

    # Step 4: latencies from the job rows.
    with psycopg.connect(database_url) as conn:
        rows = conn.execute(
            """SELECT status,
                      extract(epoch FROM started_at - created_at)  AS wait,
                      extract(epoch FROM finished_at - started_at) AS processing,
                      extract(epoch FROM finished_at - created_at) AS total
               FROM check_jobs""").fetchall()
    failed = sum(1 for r in rows if r[0] != "succeeded")
    ok = [r for r in rows if r[0] == "succeeded"]
    waits, processing, totals = ([float(r[i]) for r in ok] for i in (1, 2, 3))
    return {
        "concurrency": concurrency, "jobs": jobs, "failed": failed, "drain_seconds": round(wall, 1),
        "throughput_jobs_per_min": round(len(ok) / wall * 60, 1),
        "total_p50": round(percentile(totals, 0.5), 1), "total_p95": round(percentile(totals, 0.95), 1),
        "wait_p50": round(percentile(waits, 0.5), 1), "wait_p95": round(percentile(waits, 0.95), 1),
        "processing_p50": round(percentile(processing, 0.5), 1),
        "processing_p95": round(percentile(processing, 0.95), 1),
        "processing_mean": round(statistics.mean(processing), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=12)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--out", type=Path, default=REPO / "runs" / "loadtest")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    workdir = Path(tempfile.mkdtemp(prefix="ui-sentinel-load-"))
    server = pgserver.get_server(str(workdir / "pg"), cleanup_mode="stop")
    base_server, base_url = serve(REPO / "benchmark" / "pages" / "product.html", workdir, "base")
    head_server, head_url = serve(build_head(load_sample(SAMPLE)), workdir, "head")
    results = []
    try:
        for concurrency in args.concurrency:
            result = run_round(server.get_uri(), args.jobs, concurrency, base_url, head_url, workdir)
            results.append(result)
            print(json.dumps(result), flush=True)
    finally:
        base_server.shutdown()
        head_server.shutdown()
        server.cleanup()

    machine = f"{platform.system()} {platform.release()}, {platform.processor() or platform.machine()}"
    lines = ["# Load test: submit-to-verdict latency vs worker concurrency", "",
             f"Burst of {args.jobs} jobs (sample 001, 3 viewports, no LLM), one machine: {machine}.", "",
             "| Concurrency | Throughput (jobs/min) | Total p50 / p95 (s) | Queue wait p50 / p95 (s) "
             "| Processing p50 / p95 (s) | Failed |", "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['concurrency']} | {r['throughput_jobs_per_min']} | {r['total_p50']} / {r['total_p95']} | "
                     f"{r['wait_p50']} / {r['wait_p95']} | {r['processing_p50']} / {r['processing_p95']} | "
                     f"{r['failed']} |")
    (args.out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (args.out / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"results: {args.out / 'results.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

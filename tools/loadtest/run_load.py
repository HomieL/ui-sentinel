"""Load test: submit-to-verdict latency (p50/p95) and throughput vs worker concurrency.

Scenario ("burst"): N check jobs are submitted at once through the HTTP API,
then P worker processes with T parallel slots (threads) each drain the queue.
A layout "PxT" (e.g. 1x4, 4x1) has P*T slots in total; comparing layouts with
the same total isolates what threads in one Python process share: the GIL.
Every layout starts its workers as fresh processes, so startup cost is the same. Each job is the same
real check (sample 001: base vs head page, 3 viewports, hand-written checklist,
no LLM) served by local HTTP servers, with a distinct head SHA so idempotency
does not merge them.

Latency is split into its two parts, read from the job rows:
  queue wait = started_at - created_at   (waiting for a free worker slot)
  processing = finished_at - started_at  (the browser work itself)
  total      = finished_at - created_at

Usage: python tools/loadtest/run_load.py --jobs 12 --layouts 1x1 1x4 4x1 --repeats 2 --out runs/loadtest
Uses an embedded PostgreSQL (pgserver); nothing to set up.
"""

from __future__ import annotations

import argparse
import functools
import json
import multiprocessing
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


def parse_layout(layout: str) -> tuple[int, int]:
    """"4x2" -> (4 processes, 2 threads each)."""
    processes, _, threads = layout.lower().partition("x")
    return int(processes), int(threads)


def drain_in_process(database_url: str, artifacts_dir: Path, cache_dir: Path, threads: int) -> None:
    """One worker process: drain the queue with `threads` parallel jobs, exit when it is empty.

    Top-level so multiprocessing can start it in a fresh interpreter (spawn): its own GIL.
    """
    services = Services(database_url=database_url, runner=default_runner(artifacts_dir, cache_dir))
    queue = create_app(procrastinate.PsycopgConnector(conninfo=database_url), services)
    run_worker(queue, wait=False, concurrency=threads, install_signal_handlers=False, listen_notify=False)


def run_round(admin_url: str, jobs: int, layout: str, base_url: str, head_url: str, workdir: Path) -> dict:
    processes, threads = parse_layout(layout)
    # Step 1: a fresh database per round, so rounds don't affect each other.
    name = f"load_{processes}x{threads}_{time.time_ns()}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    database_url = admin_url.rpartition("/")[0] + f"/{name}"
    services = Services(database_url=database_url, runner=lambda submission, job_id: {})  # API side only
    api_queue = create_app(procrastinate.PsycopgConnector(conninfo=database_url), services)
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
        # Step 3: drain the queue with P processes x T threads, all started together.
        context = multiprocessing.get_context("spawn")   # fresh interpreters on every OS
        artifacts = workdir / f"artifacts-{name}"
        started = time.perf_counter()
        workers = [context.Process(target=drain_in_process,
                                   args=(database_url, artifacts, workdir / "cache", threads))
                   for _ in range(processes)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        wall = time.perf_counter() - started
        assert all(worker.exitcode == 0 for worker in workers), [w.exitcode for w in workers]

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
        "layout": f"{processes}x{threads}", "processes": processes, "threads": threads,
        "slots": processes * threads, "jobs": jobs, "failed": failed, "drain_seconds": round(wall, 1),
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
    parser.add_argument("--layouts", nargs="+", default=["1x1", "1x4", "4x1"],
                        help="processes x threads per process, e.g. 1x4 4x1")
    parser.add_argument("--repeats", type=int, default=1, help="rounds per layout (rounds are interleaved)")
    parser.add_argument("--out", type=Path, default=REPO / "runs" / "loadtest")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    workdir = Path(tempfile.mkdtemp(prefix="ui-sentinel-load-"))
    server = pgserver.get_server(str(workdir / "pg"), cleanup_mode="stop")
    base_server, base_url = serve(REPO / "benchmark" / "pages" / "product.html", workdir, "base")
    head_server, head_url = serve(build_head(load_sample(SAMPLE)), workdir, "head")
    results = []
    try:
        # Interleaved (1x4, 4x1, 1x4, 4x1, ...) so a slow drift of the machine hits every layout alike.
        for repeat in range(args.repeats):
            for layout in args.layouts:
                result = run_round(server.get_uri(), args.jobs, layout, base_url, head_url, workdir)
                result["repeat"] = repeat + 1
                results.append(result)
                print(json.dumps(result), flush=True)
    finally:
        base_server.shutdown()
        head_server.shutdown()
        server.cleanup()

    machine = f"{platform.system()} {platform.release()}, {platform.processor() or platform.machine()}"
    lines = ["# Load test: submit-to-verdict latency vs worker layout (processes x threads)", "",
             f"Burst of {args.jobs} jobs (sample 001, 3 viewports, no LLM), one machine: {machine}, "
             f"{multiprocessing.cpu_count()} logical CPUs.", "",
             "| Layout | Slots | Round | Throughput (jobs/min) | Total p50 / p95 (s) | Queue wait p50 / p95 (s) "
             "| Processing p50 / p95 (s) | Failed |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['layout']} | {r['slots']} | {r['repeat']} | {r['throughput_jobs_per_min']} | "
                     f"{r['total_p50']} / {r['total_p95']} | {r['wait_p50']} / {r['wait_p95']} | "
                     f"{r['processing_p50']} / {r['processing_p95']} | {r['failed']} |")
    (args.out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (args.out / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"results: {args.out / 'results.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# ADR 0004: Check service: Postgres-backed job queue, idempotent jobs and reporting

- Status: Accepted (M5)
- Date: 2026-12-08
- Issue: #1

## Context

The CLI checks one PR on one machine. A service must accept checks from CI or webhooks, run them on a pool of browser workers, survive restarts and duplicate deliveries, and report each PR's verdict exactly once. GitHub retries webhooks, CI re-runs jobs, and a PR gets new commits while an old check is still running, so duplicates and races are normal, not edge cases.

## Decisions

1. **PostgreSQL is both the database and the queue (Procrastinate).** Procrastinate stores jobs in Postgres and hands them out with row locks. One stateful component instead of two (no Redis). Job state survives restarts, and a job row and its result live in the same database, so they cannot disagree after a crash. Its features map directly onto our needs:
   - `queueing_lock`: at most one *waiting* job per key. A duplicate submission while one is queued raises `AlreadyEnqueued`.
   - `lock`: jobs sharing a lock run one at a time, in order: **one check per PR at a time**.
   - `RetryStrategy(retry_exceptions=...)`: exponential backoff, retrying **only infrastructure errors** (browser crash, timeout, connection). A page that genuinely fails a check is a result, not an error, and must never be retried.
   - Sync tasks run in their own thread, which suits Playwright's sync API.
   - `InMemoryConnector` lets unit tests run without a database.
   - Rejected: Celery (heavier, needs a broker), RQ (Redis-only, slowest in published dispatch benchmarks), ARQ (maintenance-only).
2. **Idempotency is enforced by the database, not by luck.** Each submission has an `idempotency_key` = sha256(repo, PR, head SHA, base URL, head URL, pages, intent). A `UNIQUE` constraint plus `INSERT ... ON CONFLICT DO NOTHING` means two simultaneous identical submissions produce one job. The second caller gets the existing job. This is also the result cache "keyed by commit SHA": a re-delivered webhook for the same head SHA returns the finished verdict without running anything.
3. **GitHub reporting is idempotent by stored id.** The first report creates a check run and stores its id on the job row. Every later report (retries, status changes) updates that id. GitHub's `external_id` is set to our job id for traceability, but GitHub does not enforce its uniqueness, so it is not relied on.
4. **The sandbox allowlist comes from the job.** A worker only lets the browser load the hosts of the job's base and head URLs. Everything else is blocked, as are all non-GET requests (unchanged from Phase 1).
5. **Where base/head URLs come from is outside the service.** v1 takes URLs (e.g. preview deployments built by the project's own CI). Building arbitrary repositories inside the service is a non-goal for now.

## Consequences

- Throughput is bounded by Postgres row-lock dispatch, which is far below what this workload needs: a check takes seconds of browser time, so dispatch overhead does not matter. Load tests report submit-to-verdict p50/p95 per worker concurrency.
- A worker killed mid-job cannot raise anything, and its job stays `doing` (holding the PR's `lock`) until something intervenes. **Stalled-job recovery** (implemented 2026-12-09):
  - Detection is by **missed heartbeats**, not by job age. Workers send a heartbeat every 10 s, and a worker silent for 30 s counts as dead. A job-age timeout would wrongly re-queue a slow job whose worker is alive.
  - A periodic sweep task (every 15 s, on every worker) re-queues the dead worker's jobs with Procrastinate's `get_stalled_jobs` + `retry_job`. It runs under a `lock`, so two sweeps never act on the same stale list. It also marks our job row `queued` first, so the API never claims a job is running when nobody is running it.
  - **A crash uses up an attempt.** Otherwise a page that crashes every worker (e.g. Chromium running out of memory) would be re-queued forever. Both counters count a lost run: our row in `execute_job` Step 1, Procrastinate's in `retry_job`. The delivery after the last allowed attempt is refused (`WorkerDiedTooOftenError`, not retryable) without rendering the page.
  - Measured with `docker kill` on the worker container holding a job: the other replica finished it **52 s** after the kill (30 s heartbeat allowance, up to 15 s until the next sweep, about 10 s for the rerun). That is the worst-case added latency for a crash; shortening it trades against false "dead" verdicts on a briefly stalled worker.
  - At-least-once, not exactly-once: if a worker only *looked* dead (e.g. a 30 s pause), its job can run twice. Reruns are safe: a run writes only its own artifacts directory and finishes with a conditional `UPDATE ... WHERE status = 'running'`; the check run on GitHub is updated by its stored id.
- Tests use a real embedded PostgreSQL (`pgserver`) for integration and e2e tests, and `InMemoryConnector` for unit tests.

## Scaling (measured)

Measured 2026-12-09 on one 32-core Windows laptop with `tools/loadtest/run_load.py`: a burst of 16 jobs, each a full 3-viewport check, no LLM. A layout PxT means P worker processes with T threads each. All layouts start their workers as fresh processes, and rounds are interleaved.

**Question.** The first load test scaled sub-linearly (4 slots gave ~3x throughput) and per-job time grew with concurrency. Is it the GIL?

**Experiment 1: same slots, threads vs processes** (pure-Python pixelmatch). Throughput in jobs/min, per-job processing p50 in parentheses, round 2 (round 1 of 1x4 and 2x2 overlapped with another CPU-heavy run on the machine):

| Slots | 1 process x N threads | N processes x 1 thread |
|---|---|---|
| 1 | 4.7 (12.7 s) | same |
| 4 | 14.3 (16.5 s) | 18.2 (13.0 s) |
| 8 | 20.9 (22.5 s) | 33.8 (13.6 s) |

Processes keep the single-job time; threads stretch it. So the threads were waiting on something only they share: the interpreter. A profile of one check showed ~4.6 s of Python CPU, of which ~3.6 s (under the profiler) was the pure-Python pixelmatch loop (2.7 M calls to `color_delta`).

**Fix.** Use the C++ port `pybind11-pixelmatch` (MIT, wheels for Windows/Linux/macOS). It was accepted only after a differential test: on all 73 real screenshot pairs under `runs/`, its mask was identical to the pure-Python one (0 differing pixels), and it was 53x faster. The pure-Python port stays as the test oracle (`tests/test_pixelmatch_backend.py`, including Hypothesis-generated images).

**Experiment 2: same layouts after the fix** (two rounds):

| Layout | Throughput (jobs/min) | Processing p50 | Submit-to-verdict p95 |
|---|---|---|---|
| 1x1 | 5.0 / 4.5 | 11.5 / 13.1 s | 184 / 202 s |
| 1x4 | 19.8 / 17.0 | 11.9 / 13.6 s | 49 / 56 s |
| 4x1 | 20.0 / 17.4 | 11.7 / 13.4 s | 48 / 55 s |
| 1x8 | 36.5 / 31.3 | 12.6 / 14.5 s | 26 / 31 s |
| 8x1 | 32.9 / 32.3 | 13.8 / 13.7 s | 29 / 30 s |

Threads now match processes, and 8 slots give ~7x one slot.

**Consequences.**
- A single uncontended job barely got faster (~12.5 s): pixelmatch was ~1 s of it, and most of a job is waiting on Chromium. The fix pays off only under concurrency, which is exactly where the bottleneck was.
- Threads are fine again, so a worker can keep using `--concurrency` (one process, shared PostgreSQL connections). Replicas (processes, containers) remain the way to go beyond one machine.
- Any new pure-Python, CPU-heavy step in a job (e.g. the shift-explanation check on large regions) would reintroduce the same contention. Re-run this experiment when the pipeline changes.


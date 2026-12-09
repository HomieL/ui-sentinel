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
- A worker killed mid-job leaves its `lock` held until the job is marked failed or retried (Procrastinate behavior). Stalled-job recovery has to be handled explicitly (planned: a periodic sweep of jobs `doing` longer than a timeout).
- Tests use a real embedded PostgreSQL (`pgserver`) for integration and e2e tests, and `InMemoryConnector` for unit tests.

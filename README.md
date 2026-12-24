# UI Sentinel

**Intent-conformance checks for AI-authored UI pull requests.**

| | |
|---|---|
| **Engineering** | Intent verification for AI-written UI changes · DOM, accessibility-tree and geometry diffs before pixels · noise controls for dynamic content · responsive checks at three viewports · Playwright automation · a Postgres-backed check service · precision and recall evaluation |
| **Results** | Held-out real pages: 10 of 11 regressions caught, 22 false findings vs. 302 for a pixel-diff baseline ([table](#real-pages-measured-2026-12-10), [per sample](docs/research/eval-v2-heldout-results.md)). 8 worker slots give about 7× one slot after a GIL bottleneck was removed ([ADR 0004](docs/adr/0004-check-service-architecture.md#scaling-measured)). |
| **Run it** | [Quickstart](#quickstart-phase-1-structure--geometry--pixel-layers-no-llm-yet) · tests: `pytest` · service: `docker compose up --build` |

> Status: the diff layers, the intent checklist with replay (M3), the real-page benchmark (M4) and the check service (M5) are built and tested.
> The LLM compile step has NOT yet been run against the real API, so there are no measured numbers for compile quality or cost; benchmark numbers use oracle intent.

## The problem

Baseline visual-regression tools answer one question: *did the UI change?*
A PR in which an AI agent edits the UI is *supposed* to change the UI, so that question stops being useful.

UI Sentinel answers two different questions, given a PR and its stated intent (PR description, linked issue, or design note):

1. **Was the requested change actually made?**
2. **Did the PR break anything it was not asked to touch?**

Each visual difference gets one of three labels, and each label comes with reproducible evidence (screenshots, DOM/accessibility-tree diffs, replayable assertions):

| Label | Meaning |
|---|---|
| `intended` | Matches what the intent asked for |
| `regression` | Not asked for, and it breaks something |
| `noise` | Dynamic content (timestamps, ads, carousels); ignored |

Separately, a requirement in the intent that never shows up in the rendered UI is reported as **`incomplete`**.

## How it works (planned)

```
PR (base SHA, head SHA, description)
  │
  ├─ 1. Compile intent → checklist        (the only LLM call; result cached as Playwright assertions)
  ├─ 2. Render base & head                (worker pool × viewports, with noise controls)
  ├─ 3. Layered diff, cheap → expensive   (DOM/a11y tree → pixels → vision model on suspicious regions only)
  ├─ 4. Judge against the checklist       (intended / regression / noise / incomplete)
  └─ 5. Comment on the PR with evidence
```

See [docs/design.md](docs/design.md) for the full design, and [docs/adr/](docs/adr/) for the key decisions.

## Quickstart (Phase 1: structure + geometry + pixel layers, no LLM yet)

```bash
python -m venv .venv && .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m playwright install chromium

# Diff two versions of a page (files or URLs) at desktop/tablet/mobile
ui-sentinel diff benchmark/pages/product.html benchmark/samples/001-buy-blue-price-truncated/head.html --out runs/demo

# Check a PR against its intent (M3): regressions + incomplete requirements.
# Compiles the intent with ONE Claude call (cached; replays make 0 calls). Needs credentials:
#   ant auth login        # or set ANTHROPIC_API_KEY
ui-sentinel check benchmark/pages/product.html benchmark/samples/008-incomplete-buy-blue-desktop-only/head.html \n    --intent "Change the 'Buy now' button to our brand blue (#2563eb) on all screen sizes." --out runs/check
# Same, with a hand-written checklist instead of the LLM (no credentials needed):
ui-sentinel check ... --checklist tests/fixtures/checklists/buy-button-blue.json

# Score pixel-only vs structural vs layered on the labeled samples
ui-sentinel eval --out runs/eval

# Render an unchanged page N times and count false positives, noise controls off vs on
ui-sentinel noise benchmark/noise/noisy-page.html --runs 100 --out runs/noise

pytest                       # everything: unit + browser + end-to-end milestone tests
pytest -m "not browser"      # fast unit tests only
pytest -m e2e                # milestone tests: run the real CLI and re-check the README claims
```

## Service (M5)

The same check, as a service: an HTTP API, PostgreSQL as both database and job queue, and a pool of browser workers.
Design and trade-offs: [ADR 0004](docs/adr/0004-check-service-architecture.md).

```bash
docker compose up --build          # postgres + init-db + api (:8000) + 2 workers x 2 browsers
curl -X POST localhost:8000/api/checks -H 'content-type: application/json' -d '{
  "repo": "owner/name", "pr_number": 12, "head_sha": "abc1234",
  "base_url": "https://example.com", "head_url": "https://pr-12.preview.example.com",
  "intent": "Make the Buy now button brand blue (#2563eb)", "pages": ["/", "/pricing"]}'
curl localhost:8000/api/checks/1   # status, attempts, verdict
```

- **Idempotent:** the same (repo, PR, head SHA, URLs, pages, intent) returns the existing job; enforced by a UNIQUE key in Postgres, including under concurrent submissions.
- **One check per PR at a time** (queue lock). **Retries only for transient errors** (browser crash, timeout, unstable page), at most 3 runs.
- **A dead worker loses no work:** a periodic sweep re-queues jobs whose worker stopped sending heartbeats. Measured by `docker kill`-ing the worker container mid-job: the other replica finished the job 52 s later. A job that kills every worker fails after 3 runs instead of looping.
- **GitHub reporting** as one check run per job, created once and then updated (needs a GitHub App: `UI_SENTINEL_GITHUB_APP_ID` + `UI_SENTINEL_GITHUB_PRIVATE_KEY_FILE`).
- **Sandbox:** the browser may only load the job's base and head hosts; all non-GET requests are blocked.
- Without Docker: `ui-sentinel init-db`, `ui-sentinel serve`, `ui-sentinel worker --concurrency 2` with `UI_SENTINEL_DATABASE_URL` set.
- **Load test** (`tools/loadtest/run_load.py`, one 32-core Windows laptop, embedded PostgreSQL): a burst of 16 jobs,
  each a full 3-viewport check of sample 001 (no LLM). Layout = worker processes x threads per process; 2 interleaved
  rounds each (round-to-round spread is about 10-15%). Full tables: [ADR 0004](docs/adr/0004-check-service-architecture.md#scaling-measured).

  | Layout | Throughput, pure-Python pixelmatch (jobs/min) | Throughput, C++ pixelmatch (jobs/min) | Submit-to-verdict p95, C++ |
  |---|---|---|---|
  | 1x1 | 4.3 / 4.7 | 5.0 / 4.5 | 184 / 202 s |
  | 1x8 (threads) | 21.4 / 20.9 | **36.5 / 31.3** | 26 / 31 s |
  | 8x1 (processes) | 33.7 / 33.8 | 32.9 / 32.3 | 29 / 30 s |

  The first load test scaled sub-linearly. Holding the slot count fixed and moving slots from threads into processes
  showed why: 8 processes beat 8 threads by 1.6x, and per-job time grew with threads only. A profile pointed at the
  pure-Python pixelmatch loop holding the GIL. Replacing it with the C++ port (identical masks on all 73 real
  screenshot pairs; differential test in CI) made threads as fast as processes: 8 slots now give ~7x one slot.
  In a burst, p95 is mostly queue wait.
- Status: tested end to end in-process against a real PostgreSQL (embedded, via `pgserver`), and as the real
  docker-compose stack (postgres:16, API, 2 worker replicas) by `pytest -m docker`, including the chaos test above.
  **The GitHub App path has not been run yet.**

## Repository layout

```
docs/
  design.md          design doc: problem, non-goals, architecture, benchmark, metrics, risks
  adr/               architecture decision records
src/ui_sentinel/     the service (Python)
tests/
benchmark/samples/   labeled benchmark cases (injected bugs and real agent PRs)
```

## Benchmark & metrics

The benchmark measures recall, false-positive rate (especially on clean PRs), cost per PR, and end-to-end latency per PR.

### Phase-1 results (measured 2026-12-08, one Windows laptop)

**Layer ablation.** 10 injected-bug samples (6 with regressions, 4 clean), 3 viewports each, 12 labeled (regression, viewport) pairs. Oracle intent: the labels say which elements the PR was meant to change. `ui-sentinel eval` writes per-sample details to `runs/eval/results.md`.

| Method | Recall | False-positive findings | Clean PRs flagged |
|---|---|---|---|
| Pixel diff only (pixelmatch, classic visual-regression baseline) | 3/12 | 73 | 1/4 |
| Structure + geometry (L1 + L3) | 9/12 | 0 | 0/4 |
| Layered (L1 + L3 + pixel regions they don't explain) | 12/12 | 1 | 0/4 |

- The 3 bugs the structure layer misses are all in one sample (010): a background-image regression that leaves no trace in the recorded DOM/styles. The pixel layer catches it.
- The one remaining layered false positive was the extra strip of a page that became wider than the phone screen (sample 004). It is caused by the real bug, but it was counted as a false positive under the scoring rules. Since 2026-12-10 it is explained as a page-size change (ADR 0002, rule 4c), so this table's layered row is now 12/12, 0, 0/4.
- Scoring rules are in [evaluation.py](src/ui_sentinel/evaluation.py); the design choices behind the numbers are in [ADR 0002](docs/adr/0002-separate-consequences-from-changes.md).
- Mean time per sample (3 viewports × 2 renders + all diffs, browser reused): **6.7 s** (max 11.4 s) with the pure-Python pixelmatch used at the time; about 5 s since the switch to the C++ port (ADR 0004).
- Reused vs hand-written components: [ADR 0003](docs/adr/0003-reuse-proven-tools.md) (Argos stabilization, axe-core, pixelmatch).

**Noise controls.** The same page rendered 100 times (99 comparisons against run 0), nothing changed:

| | Pixel layer: runs with a false positive | Structure layer: runs with a false positive |
|---|---|---|
| Noise controls off | 99/99 (mean 3.7 regions) | 99/99 (mean 8.3 findings) |
| Noise controls on | 0/99 | 0/99 |

**Caveats.** These numbers come from a small synthetic benchmark the author built: one base page, with the bugs and noise sources chosen to exercise each layer. They show that the mechanisms work on known bug classes. They do not show accuracy on real projects.

### Real pages (measured 2026-12-10)

Nine new samples on four of Bootstrap's official example pages (pricing, checkout, product, album; MIT), imported reproducibly
by [tools/benchmark/import_bootstrap_examples.py](tools/benchmark/import_bootstrap_examples.py). Unlike the synthetic page,
they have almost no `data-testid`/`id`, so elements are matched by DOM path. Each sample is a realistic "agent PR" (5 with a
regression, 4 clean, including a large layout move and an inserted card that shifts every later card's path). Labels were
written from screenshots (and, for one occlusion, measured boxes) **before** the tool's output on them was read.

| Layered method, samples 011-019 | Recall | False-positive findings | Clean PRs flagged |
|---|---|---|---|
| Before any change (held out: the code had never seen these pages) | 10/11 | 22 | 2/4 |
| After four fixes (dev set: these samples informed the fixes) | 11/11 | 0 | 0/4 |
| Pixel diff only, for reference (unchanged) | 2/11 | 302 | 3/4 |

The held-out row is the honest generalization number. A rerun of all 19 samples on macOS keeps recall at 23/23 but adds 34 false findings on one clean sample, so the pixel layer still depends on the platform ([eval-v3-macos-rerun-results.md](docs/research/eval-v3-macos-rerun-results.md)). The false positives fell into four classes, each fixed by a general rule
with unit tests for where it must and must not apply (details: [ADR 0002](docs/adr/0002-separate-consequences-from-changes.md), "Real pages"):

1. Equal-height cards **stretched by a sibling's change**, and an input widened when the button beside it shrank, were reported as "resized" (15 findings).
2. **The page got shorter or wider**, so pixels were compared against padding where one version has no page at all.
3. Content **moved by a fractional shift** (2.6 px): its anti-aliased edges match neither the 2 px nor the 3 px shifted base.
4. The one "miss" was a **scoring blind spot**, not a detection miss: overflowing links lie outside their nav's box by definition, so the overflow could not be matched to the labeled nav by area. The finding now names the offending elements, and matching accepts descendants.

**Next:** a fresh batch of samples written and labeled after this code is frozen, as the next held-out measurement; then a second, blind annotator (see [docs/testing.md](docs/testing.md)).

## License

TBD

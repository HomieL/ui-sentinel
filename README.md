# UI Sentinel

**Intent-conformance checks for AI-authored UI pull requests.**

> Status: Phase 1 (diff layers, benchmark v0) and M3 (intent checklist, replay, incomplete detection) are built and tested.
> The LLM compile step has NOT yet been run against the real API, so there are no measured numbers for compile quality or cost.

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
- The one remaining layered false positive is the extra strip of a page that became wider than the phone screen (sample 004). It is caused by the real bug, but it is counted as a false positive under the scoring rules.
- Scoring rules are in [evaluation.py](src/ui_sentinel/evaluation.py); the design choices behind the numbers are in [ADR 0002](docs/adr/0002-separate-consequences-from-changes.md).
- Mean time per sample (3 viewports × 2 renders + all diffs, browser reused): **6.7 s** (max 11.4 s); most of it is pure-Python pixelmatch on full-page screenshots.
- Reused vs hand-written components: [ADR 0003](docs/adr/0003-reuse-proven-tools.md) (Argos stabilization, axe-core, pixelmatch).

**Noise controls.** The same page rendered 100 times (99 comparisons against run 0), nothing changed:

| | Pixel layer: runs with a false positive | Structure layer: runs with a false positive |
|---|---|---|
| Noise controls off | 99/99 (mean 3.7 regions) | 99/99 (mean 8.3 findings) |
| Noise controls on | 0/99 | 0/99 |

**Caveats.** These numbers come from a small synthetic benchmark the author built: one base page, with the bugs and noise sources chosen to exercise each layer. They show that the mechanisms work on known bug classes. They do not show accuracy on real projects. Next: samples on real open-source front ends, and the LLM intent compiler in place of oracle intent.

## License

TBD

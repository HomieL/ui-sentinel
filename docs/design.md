# UI Sentinel — Design Doc (Draft v0)

| | |
|---|---|
| Author | Adalyn Lou |
| Status | Draft, open for review |
| Last updated | 2026-12-08 |

> This is a first draft. Sections marked **OPEN** are decisions that are not made yet. No number in this document is a measured result; every metric is TBD until the baseline has been run.

---

## 1. Problem

AI coding agents now open a large share of front-end PRs. Reviewing those PRs is the bottleneck: a reviewer has to check both that the agent did what was asked and that it did not quietly break something else (a truncated price on mobile, a button pushed under a sticky header, a dark-mode color regression).

Existing visual-regression tools compare a PR against a baseline and flag **any** change. For an AI-authored UI PR, change is the whole point, so these tools either:

- flag the intended change along with everything else, and reviewers learn to click "approve all" (real regressions get approved along with the noise); or
- need hand-maintained baselines and ignore-regions, which costs the reviewer time the tool was supposed to save.

**Core question UI Sentinel answers.** Given a PR and its intent (PR description, linked issue, or design note):

- **(a) Conformance:** was every requested change actually made?
- **(b) Containment:** did the PR cause any change that was not requested and that breaks something?

Every verdict must carry **reproducible evidence**.

### 1.1 Output labels

Each detected difference between base and head gets exactly one label:

| Label | Definition |
|---|---|
| `intended` | Explained by an item in the compiled intent checklist |
| `regression` | Not explained by the checklist, and it degrades layout, content, accessibility, or interaction |
| `noise` | Caused by non-deterministic content (time, randomness, third-party embeds) that survived the noise controls |

Each checklist item that is not satisfied in head is reported as `incomplete`.

> **OPEN:** whether there should be a fourth label, `unrequested-but-harmless` (e.g. the agent also fixed a typo). For v0 such changes count as `regression` with low severity, so that the tool errs toward surfacing them.

## 2. Goals and non-goals

### Goals (v0)

1. Given `(repo, base SHA, head SHA, intent text)`, produce a labeled report with evidence.
2. Make the execution phase deterministic: re-running the same PR gives the same verdict, with no LLM call.
3. Keep the false-positive rate on clean PRs low enough that reviewers keep reading the report. The target is set after the baseline is measured.
4. Ship a public, labeled benchmark and report recall, FP rate, cost, and latency against simpler baselines.

### Non-goals

- **Not a general E2E testing platform.** No test authoring UI, no full test suites. (QA Wolf, Momentic, Checksum and Playwright's own agents already cover this.)
- **Not baseline snapshot management.** Chromatic and Percy do this well.
- **No auto-fixing** of regressions in v0.
- **Not a polished front end.** The report page stays minimal.
- **Only static and lightly interactive pages in v0.** Multi-step authenticated flows come later, if at all.

## 3. Prior art and positioning

Full findings: [research/competitors.md](research/competitors.md) (checked 2026-12-08).

**Intent-aware diff triage already exists.** Percy (beta), UI Verify, QA Wolf and Argos (with an agent) all read the PR's intent and label diffs as intended or regression. UI Sentinel cannot claim to be first.

| Tool | Reads intent? | Detects missing changes? | Evidence | AI run model | Published accuracy |
|---|---|---|---|---|---|
| Percy Visual Review Agent | Yes | Not found | Snapshots + code | Not stated | None |
| UI Verify | Yes | Not found | Pixels + vision crops | LLM per changed snapshot, every build | None |
| QA Wolf | Yes (PR + issue tracker) | Not found | Playwright screenshots | Agent per failure | None (visual) |
| Argos | Yes, via coding agent | Not found | Deterministic pixel diff | Agent per review | None |
| ui-diff (OSS) | No | No | Computed styles, a11y, axe, pixels | Rule-based | None |
| Meticulous / Momentic / Playwright agents | No evidence | No evidence | Various | Various | None |

Gaps still open: (1) detecting **incomplete** requested changes; (2) **published accuracy**, since nobody measures their intent judgment; (3) **deterministic replay** of the intent judgment; (4) intent combined with **structural** (DOM/a11y/computed-style) evidence.

**Decision (2026-12-08): keep the original system design.** The project's purpose is to demonstrate engineering depth with measured results, not to be first to market. Competitors only change how the project is pitched in one sentence: *"Those tools call an LLM on every build and publish no accuracy numbers. This one compiles intent once into deterministic checks, uses structural evidence, detects incomplete changes, and reports measured false-positive rate and cost."*

## 4. Architecture

### 4.1 Pipeline (per PR)

```
                ┌────────────────────────────────────────────────────────┐
 GitHub ──────▶ │ 1. Ingest         webhook / Action → job(repo, base, head, intent)
 (webhook/      │ 2. Compile intent LLM → Checklist (JSON) → cached by hash(intent, base SHA)
  Action)       │ 3. Render         worker pool: {base, head} × {viewports} → artifacts
                │ 4. Diff (layered) a11y/DOM diff → pixel diff → vision-model on ROIs only
                │ 5. Judge          map each diff → checklist item | regression | noise
                │ 6. Report         PR comment + check run status (idempotent)
                └────────────────────────────────────────────────────────┘
```

### 4.2 Stage 2: intent compilation (the only LLM call)

The LLM reads the intent text plus a structural summary of the base page (its accessibility tree, *not* screenshots, to keep it cheap) and emits a **Checklist**:

```jsonc
{
  "intent_hash": "sha256:…",
  "expected_changes": [
    {
      "id": "EC1",
      "description": "Buy-now button background becomes blue",
      "locator": { "role": "button", "name": "Buy now" },
      "assertion": { "kind": "css", "property": "background-color", "expect": "hue in blue range" },
      "viewports": ["desktop", "tablet", "mobile"]
    }
  ],
  "invariants": [
    { "id": "INV-default", "description": "Everything not named in expected_changes is unchanged" },
    { "id": "INV1", "description": "Price text is fully visible", "locator": { "testid": "price" },
      "assertion": { "kind": "not-truncated" } }
  ]
}
```

The checklist is validated against a JSON schema, then **translated by deterministic code** (not by the LLM) into Playwright assertions. It is cached under `hash(intent text, base SHA)`. Re-runs replay the cached assertions with zero LLM calls. See [ADR 0001](adr/0001-llm-only-at-compile-time.md).

> **OPEN:** the assertion vocabulary. v0 starts small: `css-property`, `text-equals`, `visible`, `not-truncated`, `not-overlapping`, `a11y-name`, `bbox-within`. Intent that cannot be expressed with these kinds is reported as "unverifiable", never silently dropped.

### 4.3 Stage 3: rendering and noise control

Each `(SHA, viewport)` pair is rendered in a fresh Playwright browser context with:

| Control | Why |
|---|---|
| Bundled, pinned web fonts; font smoothing disabled | Font fallback is the most common cause of pixel noise between machines |
| `prefers-reduced-motion`, CSS animations/transitions forced off, caret hidden | Removes mid-animation captures |
| Frozen clock (`page.clock`) | Removes timestamps and relative dates |
| Seeded `Math.random` | Removes random IDs and shuffles |
| Network: route third-party requests to stubs; record/replay first-party APIs | Removes ads, embeds and API drift |
| Dismiss known cookie and consent banners | Removes overlay noise |
| Wait for `networkidle` + `document.fonts.ready` + 2 stable frames | Prevents capturing half-loaded pages |

Viewports v0: desktop 1440×900, tablet 768×1024, mobile 390×844.

**Noise experiment (required, §6.3):** render an unchanged page N=100 times with controls off and then on, and report the FP rate of each layer.

### 4.4 Stage 4: layered diff (cheap → expensive)

| Layer | Input | Catches | Relative cost |
|---|---|---|---|
| L1 accessibility / DOM diff | a11y tree + computed styles of matched nodes | Text, role and name changes, removed elements, style changes | Cheapest |
| L2 pixel diff | Screenshots (pixelmatch / OpenCV), clustered into regions of interest (ROIs) | Visual-only breakage: overlap, clipping, layout shift | Cheap |
| L3 geometric checks | Bounding boxes from the DOM | Truncation (`scrollWidth > clientWidth`), overlap, off-screen | Cheap |
| L4 vision model | Only ROIs left unexplained by L1–L3; gets base crop, head crop, diff crop | Semantic judgment ("is this a regression?") | Expensive |

Only regions that are still ambiguous after L1–L3 reach L4. The ablation (§6.3) reports recall, FP rate and cost as each layer is added.

> **OPEN:** whether L4 is needed at all. If L1–L3 plus the checklist already give acceptable recall, L4 may not be worth its cost. That would be a valid finding.

### 4.5 Stage 5: judging

For each diff region:

1. If an `expected_change` assertion passes and its locator's box covers the region → `intended`.
2. Else if the region matches a noise signature (known dynamic selectors, or variance across repeated base renders) → `noise`.
3. Else → `regression`, with severity from the invariant it violates (if any) or from the L4 verdict.

For each `expected_change` whose assertion fails in head → `incomplete`.

### 4.6 Execution backend

| Concern | v0 approach |
|---|---|
| Queue | Redis + RQ (simpler than Celery; **OPEN**, see ADR to come) |
| Workers | N Playwright worker processes, one browser per worker, one fresh context per job |
| Caching | Render artifacts keyed by `(repo, SHA, viewport, render-config hash)`; checklists keyed by `(intent hash, base SHA)` |
| Retries | Bounded retries with backoff on infrastructure errors only; assertion failures are results, not errors |
| Idempotent PR updates | One check run per `(PR, head SHA)`; the comment is found by a hidden marker and edited, never duplicated |
| Agent sandbox | Network allowlist; block form submits, `POST` to non-allowlisted hosts, payment and mail endpoints |
| Storage | PostgreSQL for jobs and verdicts; local disk / S3-compatible storage for images |
| Observability | Structured logs per job ID; per-stage latency histograms; p95 measured by load test |

## 5. Data model (sketch)

```
Job(id, repo, pr_number, base_sha, head_sha, intent_hash, status, created_at)
Checklist(intent_hash, base_sha, json, model, prompt_version, created_at)
Render(id, repo, sha, viewport, config_hash, screenshot_uri, a11y_uri, dom_uri)
Finding(id, job_id, viewport, label, severity, checklist_item_id?, evidence_uris[], layer)
```

## 6. Benchmark and evaluation

### 6.1 Datasets

1. **Injected bugs (controlled).** Take real open-source front ends, apply a *requested* change, and inject zero or more *unrequested* bugs from a fixed taxonomy:
   - layout shift, text truncation, element overlap, responsive breakpoint failure, theme/dark-mode regression, a11y regression (lost label, contrast), interaction failure (hidden or disabled control)

   Ground truth is known by construction, so recall can be computed exactly.
2. **Real agent PRs.** (a) Have coding agents complete real UI tasks on OSS repos; (b) collect public agent-authored front-end PRs, respecting licenses and ToS. Labeled by hand.
3. **Clean PRs.** Intended change only, no bug. This set exists to measure the false-positive rate.

### 6.2 Labeling

- A written annotation guide (`docs/benchmark/annotation-guide.md`, to be written) with the label definitions from §1.1 and worked examples.
- A second annotator independently labels a subset; report Cohen's κ.

### 6.3 Experiments

| Experiment | Compares |
|---|---|
| Baseline | Pixel diff only (what a baseline tool would report) |
| Layer ablation | L1 → +L2 → +L3 → +L4; recall / FP / cost per step |
| Noise controls | 100 unchanged renders, controls off vs. on |
| Determinism | Same PR re-run K times: verdicts identical? LLM calls on re-run = 0? |
| Backend load | Concurrent PRs vs. p50/p95 latency and worker count |

### 6.4 Metrics

| Metric | Definition |
|---|---|
| Recall | Detected regressions / labeled regressions (also per bug category) |
| FP rate | PRs with ≥1 false `regression` / clean PRs; also false findings per PR |
| Incomplete detection | Correctly flagged missing changes / labeled missing changes |
| Cost per PR | LLM + vision tokens in $, cold (first run) and warm (replay) |
| Latency per PR | Webhook received → check run completed, p50 / p95 |

**Targets: TBD after the baseline run.**

## 7. Tech stack

Python 3.12, FastAPI, Playwright (Python), Redis + RQ, PostgreSQL, pixelmatch / OpenCV, axe-core (injected via Playwright), GitHub App + Actions, Docker Compose.

## 8. Milestones

| # | Milestone | Exit criterion | Status |
|---|---|---|---|
| M0 | Repo, design doc, competitor check | This doc reviewed; competitor findings written up | Done |
| M1 | Minimal pipeline (CLI) | `ui-sentinel diff base.html head.html` → a11y diff + pixel diff image | Done |
| M2 | First benchmark samples | "Make Buy-now blue" + mobile price truncation, detected end to end | Done (10 samples) |
| M3 | Intent compiler + replay | Checklist JSON → Playwright assertions; re-run makes 0 LLM calls | Built: compile (Claude, structured output, cached), replay via Playwright assertions, incomplete detection; e2e with hand-written checklists + fake client. **Not yet run against the real API** |
| M4 | Injected-bug benchmark v1 + baseline numbers | First measured recall / FP table | Phase-1 table done (oracle intent); 9 samples on real pages (Bootstrap examples) with held-out and after-fix numbers. Next: a fresh held-out batch, blind second annotator |
| M5 | Backend (queue, workers, cache, GitHub App) | PR comment on a real repo (trace.run / AlgoQuest) | Built (ADR 0004): API, Postgres queue, workers, idempotency, retries, stalled-job recovery, check-run reporting, load test, Docker stack + chaos test. Not yet: real GitHub App, real repo |
| M6 | Real agent PR study + write-up | Blog post; upstream reports of verified regressions only | |

### Phase-1 known limitations

- **Element matching by key.** `data-testid`, then `id`, then a DOM path anchored at the nearest ancestor with one. Real OSS pages have few testids, so inserted siblings will show up as removed+added pairs. Next step: match by tag + text + role similarity.
- **Accessibility rules** come from axe-core (WCAG 2.0/2.1 A+AA), but only for elements outside iframes and shadow roots. Which components are reused and which are hand-written: [ADR 0003](adr/0003-reuse-proven-tools.md).
- **Geometry checks** (truncation, overlap, occlusion, overflow) are still hand-written, because no maintained library exists. Each one is covered by a browser test.
- **Occlusion** is checked only inside the first viewport, because `elementFromPoint` only sees the viewport.
- **Fonts** are system fonts (Arial). Renders are stable on one machine; cross-machine stability needs a pinned Docker image.
- **The benchmark is small:** 19 samples, 10 on one synthetic page and 9 on four real (Bootstrap example) pages, all written and labeled by the author. The real-page numbers include a held-out measurement, but the bugs are still injected, not observed in real agent PRs.

## 9. Risks

| Risk | Mitigation |
|---|---|
| Someone already ships intent-conformance checks | **Happened** (§3). Differentiate on measured accuracy, `incomplete` detection and deterministic replay; compare against those tools' approach in the benchmark |
| Intent text too vague to compile | Report "unverifiable" honestly; measure how often this happens |
| Vision model too inaccurate or too expensive | Ablation decides; L4 may be dropped, and that gets reported |
| Real agent PRs contain few regressions | Weight the evaluation toward the injected-bug benchmark |
| Rendering noise dominates (fonts, CI machines) | Pin a Docker image for rendering; quantify with the noise experiment |
| Scanning OSS PRs annoys maintainers | Report only verified issues, at low volume, following each repo's contribution guidelines |

## 10. Open questions

1. ~~Does a competitor already do this?~~ Yes, partly (§3). Open: which repositioning to take.
2. Should `unrequested-but-harmless` be a separate label?
3. How should the base and head of a repo be served: static build vs. dev server vs. Storybook stories? (Storybook would make page discovery much easier for component-library repos.)
4. How does the tool decide which pages and routes to render for a PR: from the changed files, from the intent, or from a config file?
5. RQ or Celery?

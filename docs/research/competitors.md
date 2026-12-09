# Competitor check: does anyone already do intent conformance?

- Date checked: 2026-12-08
- Method: web search, then reading each vendor's own docs and product pages
- Caveat: everything below is **vendor-stated**. No tool publishes accuracy numbers, so nothing here says how well any of them work. "Not found" means "not on the pages read", not "does not exist".

## TL;DR

**The core premise of the original pitch is no longer true.** As of late 2026, at least four products read the PR's intent and classify each visual diff as intended or a regression:

- Percy (beta)
- UI Verify
- QA Wolf
- Argos (agent-driven workflow)

"First tool that judges UI diffs against PR intent" is not a defensible claim.

Four gaps remain open (none of them appears on any page read):

1. **Incomplete detection.** No tool checks whether a *requested* change was actually implemented. Every tool classifies only the diffs that occurred.
2. **Published accuracy.** No tool publishes recall, false-positive rate, or any benchmark for its intent judgment.
3. **Deterministic replay of the intent judgment.** Where the mechanism is described, the LLM runs per changed snapshot on every build (UI Verify), or an agent re-reviews each build (Argos). None compiles intent into replayable assertions.
4. **Structural evidence combined with intent.** The intent-aware tools work on screenshots and pixel diffs. The one tool that uses computed styles, the accessibility tree and axe (ui-diff) has no notion of intent.

## Per tool

| Tool | Reads PR intent? | Detects missing changes? | Compares against | Evidence used | AI run model | Published accuracy |
|---|---|---|---|---|---|---|
| **Percy** Visual Testing Plugin + Visual Review Agent | **Yes.** `/percy-visual-intent` writes an intent section into the PR description; `/percy-gate` "classifies each difference against your intent and code" | Not found. Verdicts: Expected, Likely bug, Unplanned change, Likely flaky, Asset-capture issue, Needs human | Approved baseline | Snapshots + code context | Not stated | None |
| **UI Verify** | **Yes.** Its judge "reads your pull request's intent and tells an intended change from a real regression" | Not found. Labels: Intended, Regression, Flake | Accepted, versioned baseline | Pixel diff; vision model on before/after crops | "One call" per changed snapshot, every build | None |
| **QA Wolf** | **Yes.** Its agent "reads the pull request behind the run" and checks the issue tracker; it asks a human when unsure | Not found | Playwright `toHaveScreenshot()` baseline, ~1% tolerance | Screenshots | Agent per failure | None for visual (general: 93% on 1,567 evals; 75% of failing tests settled without a person) |
| **Argos** | **Yes, via a coding agent.** The agent reads the PR, pulls the diffs from the CLI, and suggests approve or request changes against the PR intent | Not found | Baseline build | Deterministic pixel diff; AI only interprets | Agent per review | None |
| **ui-diff** (MIT, open source, very new) | **No.** Summary is built from measured changes; optional Figma comparison | No ("problems that already existed on base aren't reported") | PR base commit (git worktrees) | Computed styles, layout shift, copy, contrast, axe-core, pixels | Rule-based; deterministic capture (frozen clock, seeded random, double base load) | None |
| **Meticulous** | No evidence | No evidence | Base vs head, replaying recorded user sessions | Pixel keyframes, DOM, network | Deterministic replay | None (qualitative claims only) |
| **Momentic** | No evidence. Test selection is from the code diff | No evidence | Hand-written YAML tests on preview URL | Screenshot assertions (`assertVisually`) | AI reasons over a screenshot at run time | None |
| **Playwright test agents** (planner/generator/healer) | Partly: the planner accepts a PRD for *test planning*, not for PR verdicts | No | Live app; generated spec files | DOM | AI at authoring time; output is ordinary specs | None |

Not checked yet: Applitools (Visual AI), Chromatic, Builder.io's quality review agent, DemoBot, QA.tech.

## What this means for UI Sentinel

Intent-aware diff triage now exists as a commercial feature. So the project cannot claim to be first; it has to be **better and measurably so**, or **cover what the others leave out**. Candidate repositionings (decision pending, see design doc §3):

- **A. Benchmark-first.** "Commercial tools started judging UI diffs against PR intent in 2026, but none publishes how accurate that is." Build the open, labeled benchmark, then evaluate approaches on it: pixel-only, ui-diff-style structural, per-diff vision LLM (the UI Verify / Percy style), and our compiled-checklist approach. This keeps the benchmark as the main asset, and the results are useful even if our approach loses.
- **B. Requirement coverage.** Lead with `incomplete` detection: "the agent said it did X; did X actually ship, on every viewport?" No tool found does this.
- **C. Deterministic and cheap.** Compile once, then replay: 0 LLM calls on re-runs, identical verdicts. This only matters if it is backed by measured cost and determinism numbers against the per-diff LLM style.

These combine naturally. **A** is the frame, and **B** and **C** are the claims the benchmark tests.

## Sources

- Percy Visual Testing Plugin: https://www.browserstack.com/docs/percy/ai-agents/visual-testing-plugin
- UI Verify AI judge: https://uiverify.ai/ai-judge, https://uiverify.ai/, https://uiverify.ai/blog/ai-visual-review-in-ci
- ui-diff: https://github.com/davidamunga/ui-diff
- QA Wolf: https://qawolf.com/solutions/visual-diff-testing, https://docs.qawolf.com/deployment-testing/pr-testing
- Argos: https://argos-ci.com/docs/review-builds-with-ai-agents, https://argos-ci.com/docs/diff-algorithm, https://argos-ci.com/changelog/2026-04-20-agent-pr-reviews
- Meticulous: https://meticulous.ai/how-it-works, https://app.meticulous.ai/docs/built-in-checks
- Momentic: https://momentic.ai/docs/guides/use-cases/pr-testing.md, https://momentic.ai/docs/reference/commands/assert-visually.md
- Playwright test agents: https://playwright.dev/docs/test-agents

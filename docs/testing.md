# How we know the tests mean something

Passing tests show that the code matches the author's expectations. They do not show that those expectations are right. Code, tests and benchmark labels all have one author here, so a wrong belief would show up in all three, and every test would still pass. This document lists what each kind of check can and cannot establish, and where the expected answer (the *oracle*) comes from.

## Layers of checks

| Check | Question it answers | Where the expected answer comes from | Command |
|---|---|---|---|
| Unit tests | Does each function do what its author intended? | The author | `pytest -m "not browser"` |
| Browser tests | Does each in-page check behave right on a real Chromium render? | Tiny pages whose answer is obvious by construction (e.g. 40px box, long nowrap text → truncated) | `pytest -m "browser and not e2e"` |
| Server-witness tests | Did the sandbox really block the request? Did stabilization really wait? | **An HTTP server's request log**, and content that only arrives after Argos's wait. Both are independent of the page and of our code | `tests/test_render_server.py` |
| Property tests (Hypothesis) | Do the rules hold for *any* input, not just the cases I thought of? | Laws that need no answer key: identity, symmetry, translation invariance, "pre-existing issues are never reported" | `tests/test_properties.py` |
| Metamorphic tests | Does the whole pipeline obey the same laws on real renders? | Self-comparison must be silent; an invisible addition must be silent; a new problem must not also be new when the PR is reverted | `pytest tests/e2e/test_metamorphic.py` |
| E2E milestone tests | Does the real CLI still produce the claims in the README? | The README's claims | `pytest -m e2e` |
| Fault injection (hand-picked) | Would the tests notice if a check were broken? | Each fault is a realistic bug; a test must fail | `tools/testing/fault_injection.py` |
| Mutation testing (cosmic-ray) | Same question, for every operator and constant in the core modules | Any surviving mutant is a test gap or an equivalent change; each is triaged by hand | see below |
| Differential test (ui-diff) | Does an independent implementation agree? | Disagreements are settled by **looking at the screenshots** | `tools/differential/compare_with_ui_diff.py` |
| Benchmark labels | Is a finding a real regression? | Screenshots inspected by the author. **Weakest link:** same author as the code. Needs a second, blind annotator | `ui-sentinel eval` |

## What these checks found (2026-12-08)

- **An ineffective test.** The first sandbox test fetched `https://example.com` from a `file://` page and passed when the fetch failed. It also passed with the sandbox removed, because the browser's own cross-origin rules blocked the request. Found by fault injection. It was replaced with a server-witness test.
- **Untested safety code.** The sandbox's "block non-GET" branch was never executed by any test (coverage), and removing it went unnoticed (fault injection). It is now covered by the server-witness test.
- **A test that did not test what its name said.** "Argos hides the caret" also passed without Argos, because Playwright's `caret="hide"` does the same thing. Replaced by an `aria-busy` wait test that only Argos can pass.
- **An unconsidered boundary.** A property test found that a pixel whose shift source lies outside the screenshot can never be "explained as moved". This was then made an explicit, documented decision: be conservative and leave it unexplained.
- **Independent agreement.** On the 10 samples, ui-diff and UI Sentinel agree on every case both detect, and neither reports anything outside the labels. ui-diff misses the two occlusion samples (003, 007), and screenshots confirm those bugs are real.

## Known gaps (oracle problems not solved yet)

1. **Benchmark labels have the same author as the detector.** Plan: a blind annotation pass by a second person (screenshots only, no tool output), then Cohen's κ.
2. **No independent labeled dataset.** ReDeCheck's subjects have no public human labels; its 26-page replication repo is gone (404); the other subject repo has no license. VERVE and XBIDetective datasets are not yet checked.
3. **All samples come from one synthetic page.** Real open-source front ends and real agent PRs are needed before any accuracy claim generalizes.

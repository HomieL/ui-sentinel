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
| Mutation testing (cosmic-ray) | Same question, for every operator and constant in the core modules | Any surviving mutant is a test gap or an equivalent change; each is triaged by hand | see "Mutation testing results" |
| Chaos test (Docker) | Does a worker crash lose work? | `docker kill` is a real SIGKILL, so nothing in our code can paper over it; the job must still finish, with `attempts == 2` | `pytest -m docker` |
| Differential test (pixelmatch backends) | Did switching to the C++ pixelmatch change any result? | The pure-Python pixelmatch, which produced every earlier number: masks must be identical (73/73 real screenshot pairs; generated images in CI) | `tests/test_pixelmatch_backend.py` |
| Differential test (ui-diff) | Does an independent implementation agree? | Disagreements are settled by **looking at the screenshots** | `tools/differential/compare_with_ui_diff.py` |
| Label existence (browser) | Does every labeled key name an element the collector actually reports? | A real render of base and head | `tests/test_benchmark.py::test_labels_name_rendered_elements` |
| Benchmark labels | Is a finding a real regression? | Screenshots inspected by the author. **Weakest link:** same author as the code. Needs a second, blind annotator | `ui-sentinel eval` |

## What these checks found (2026-12-08)

- **An ineffective test.** The first sandbox test fetched `https://example.com` from a `file://` page and passed when the fetch failed. It also passed with the sandbox removed, because the browser's own cross-origin rules blocked the request. Found by fault injection. It was replaced with a server-witness test.
- **Untested safety code.** The sandbox's "block non-GET" branch was never executed by any test (coverage), and removing it went unnoticed (fault injection). It is now covered by the server-witness test.
- **A test that did not test what its name said.** "Argos hides the caret" also passed without Argos, because Playwright's `caret="hide"` does the same thing. Replaced by an `aria-busy` wait test that only Argos can pass.
- **An unconsidered boundary.** A property test found that a pixel whose shift source lies outside the screenshot can never be "explained as moved". This was then made an explicit, documented decision: be conservative and leave it unexplained.
- **A real bug, found while closing mutation gaps.** Writing tests to kill surviving mutants in `diff_structure.py` exposed that echo removal was symmetric: when a parent and child each looked like an inherited echo of the other, *both* findings were deleted and the change vanished from the report. Fixed by asymmetric removal (only an earlier, non-dropped finding can absorb a later one), with a regression test.
- **An off-by-one in the retry budget (M5).** Procrastinate's `max_attempts` counts *retries*, our database counts *runs*. The queue ran a 4th attempt and marked an already-failed job "succeeded". The first test missed it because it only counted runner calls; it now asserts the queue's own row (`attempts == 3`, status `failed`).
- **Both queue counters count crashes the same way.** The recovery tests confirmed it: after three runs died with their workers and a fourth delivery was refused, our row and Procrastinate both show 4 attempts. The test's first expectation (3 in the queue) was wrong: Procrastinate also counts the finishing run.
- **A silent worker.** Writing the chaos test showed the worker configured no logging, so a container printed nothing, not even which job it started. Services now log with timestamps; the chaos test uses that log to find the container to kill.
- **Independent agreement.** On the 10 samples, ui-diff and UI Sentinel agree on every case both detect, and neither reports anything outside the labels. ui-diff misses the two occlusion samples (003, 007), and screenshots confirm those bugs are real.

## Mutation testing results

Config: `tools/testing/cosmic-ray.toml`. Modules: `models.py`, `diff_structure.py`, `pipeline.py`, `evaluation.py`. Test command: `pytest -x -m "not browser"`. Each run starts from a fresh copy of the repo, because an interrupted cosmic-ray run can leave a mutated file behind.

| Module | Mutants | Survived, before | Survived, after new tests |
|---|---|---|---|
| models.py | 270 | 42 (15.6%) | 15 (5.6%) |
| diff_structure.py | 256 → 257 | 45 (17.6%) | 23 (8.9%) |
| pipeline.py | 574 | 310 (54.0%) | 233 (40.6%) |
| evaluation.py | 284 | 199 (70.1%) | 153 (53.9%) |
| **Total** | 1384 → 1385 | **596 (43.1%)** | **424 (30.6%)** |

The extra mutant comes from the echo-removal fix. The survivors that remain are not all test gaps:

- **Code that only runs in a browser** (`diff_viewport`, `run_diff`, `run_evaluation`): 174 survivors. The mutation command excludes browser tests to keep each mutant fast. This code is covered by the browser and e2e tests, but mutation testing does not measure that.
- **Markdown formatting** (`_scores_to_markdown`): 81 survivors. Low value; the e2e test checks the README numbers, not every cell format.
- **`explained_share`**: 58 survivors. Many are probably equivalent: NumPy slicing already clips out-of-range indices, so mutating the explicit `min()`/`max()` clipping or the sentinel `-1000` changes nothing. Some are real gaps that have not been triaged yet, such as sub-pixel box edges (`ceil`) and the return value for an empty region.

## Known gaps (oracle problems not solved yet)

1. **Benchmark labels have the same author as the detector.** Plan: a blind annotation pass by a second person (screenshots only, no tool output), then Cohen's κ.
2. **No independent labeled dataset.** ReDeCheck's subjects have no public human labels; its 26-page replication repo is gone (404); the other subject repo has no license. VERVE and XBIDetective datasets are not yet checked.
3. **Samples come from 5 pages (1 synthetic, 4 Bootstrap examples), with injected bugs.** Real agent PRs are needed before any accuracy claim generalizes.
4. **Held-out vs dev set.** Samples 011-019 were held out when first measured; four fixes were then made because of them, so they are now a dev set. Each new batch is measured once, before any change it motivates, and that first number is the one reported as held out.

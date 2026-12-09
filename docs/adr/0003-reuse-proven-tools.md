# ADR 0003: Reuse proven tools; hand-write only what has no maintained equivalent

- Status: Accepted
- Date: 2026-12-08

## Context

The first version of Phase 1 hand-wrote every component: page stabilization, an accessible-name check, and a per-channel pixel threshold. Hand-written code is code nobody else has verified, and every line of it has to be defended in review. For each component we searched for maintained, widely used tools (see the sources below).

## Decisions

| Component | Before | Now | Why |
|---|---|---|---|
| Page stabilization (fonts, images, loaders, carets, scrollbars, GIF/SVG animation, font smoothing) | Hand-written CSS + waits | **@argos-ci/browser 6.6.1** (MIT), vendored IIFE, the script the official Argos Playwright SDK injects | Used in production by a visual-testing product; typed global API (`beforeAll / beforeEach / waitFor / afterEach`) |
| Accessibility rules (missing names, labels, contrast...) | Hand-written, simplified accessible-name check | **axe-core 4.14.1** (MPL-2.0), vendored, injected unmodified; WCAG 2.0/2.1 A+AA rules | Industry reference implementation; also gives contrast checks (theme regressions) for free |
| Pixel comparison | `max channel diff > 24` | **pixelmatch 0.4** (ISC, Python port of mapbox/pixelmatch), upstream default threshold 0.1 | Perceptual YIQ distance + anti-aliasing detection; same algorithm family that Playwright's `toHaveScreenshot` uses |
| Region grouping | OpenCV connected components | unchanged | Already a library call |
| Accessibility tree | Playwright `aria_snapshot()` | unchanged | Already a library call |
| Time / randomness freezing | Playwright clock + seeded `Math.random` | unchanged | Playwright API; the seeded random is 8 lines |
| Geometry checks (truncation, overlap, occlusion, horizontal overflow) | Hand-written | **still hand-written** | No maintained library found. ReDeCheck (ISSTA 2017, Java, research prototype) detects responsive layout failures but cannot be embedded; ui-diff (MIT, Node, new) has similar heuristics. Our checks follow ReDeCheck's failure taxonomy (element collision, viewport protrusion, ...), and the browser tests exercise each one |
| Element matching base↔head | Hand-written key (testid → id → anchored DOM path) | **still hand-written** | Similo (similarity-based element localization, research) is the known approach, but its only implementation is a Selenium library. Revisit when real OSS pages (few testids) arrive |

## Rejected

- **axe-playwright-python (wrapper).** It reads its bundled `axe.min.js` without an explicit encoding and crashes on import on Windows with a non-UTF-8 locale (found here: GBK). The wrapper is about 10 lines (inject the script, call `axe.run`), so we vendor axe-core and do those two steps ourselves.
- **Community Claude Code "visual regression" skills** (skills.sh, Tessl registry). Unverified third-party prompts that wrap Playwright screenshots or Percy/Chromatic. They add nothing over the libraries above.

## Consequences

- Measured cost: mean time per benchmark sample rose from 4.1 s to 6.7 s, mostly from pure-Python pixelmatch on full-page screenshots. Recall and false positives stayed the same (layered: 12/12, 1 false positive, 0/4 clean PRs flagged).
- Vendored files are pinned. Updating one is a deliberate step, described in each `vendor/*/README.md`.
- MPL-2.0 (axe-core) is file-level copyleft. We ship the file unmodified, with its license.

## Sources

- @argos-ci/browser: https://github.com/argos-ci/argos-javascript (packages/browser); docs: https://argos-ci.com/docs/reference/playwright
- axe-core: https://github.com/dequelabs/axe-core
- pixelmatch (Python): https://github.com/whtsky/pixelmatch-py
- ReDeCheck: https://github.com/redecheck; Walsh, Kapfhammer, McMinn, ISSTA 2017
- Similo: Nass et al., "Similarity-based web element localization for robust test automation", arXiv:2208.00677
- ui-diff: https://github.com/davidamunga/ui-diff

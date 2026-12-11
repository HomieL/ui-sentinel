# ADR 0002: Report consequences of a change as info, and let the pixel layer report only what structure cannot explain

- Status: Accepted (Phase 1)
- Date: 2026-12-08

## Context

The first benchmark run produced many false positives that all had the same cause: **one real change has many consequences**.

- A banner inserted at the top moves every element below it. A pixel diff turns the whole page red, and a naive DOM diff reports dozens of "moved" elements.
- Adding a link makes `<nav>` wider; adding a row makes `<body>` taller.
- Changing a button's `color` changes the computed `color` of the `<span>` inside it (CSS inheritance).

A reviewer who sees 20 findings for a one-line PR stops reading, and that is exactly the failure this project exists to prevent.

## Decisions

1. **A pure move is `info`.** If an element's only change is its position, it is reported (collapsed) but does not count as a flagged finding. If the move causes damage, the geometry layer reports that damage directly (overlap, occlusion, truncation, horizontal overflow).
2. **A container that was only resized, and that contains another finding, is `info`.** The child finding is the real change.
   - **2b. A neighbor that was only resized, whose parent holds a real change, is `info`** *(2026-12-10)*. In a flex/grid row the cells share a height, so when one card grows the others are stretched; when a button shrinks, the input beside it widens. "Real change" = a warning that is not itself resized-only, so two stretched siblings can never justify each other.
3. **Inherited style echoes are dropped.** A child finding is dropped when it changed only styles, those changes are a subset of an enclosing finding's style changes, and it sits inside that finding's box.
4. **In the layered method, a pixel region is reported only if the structure/geometry layers explain less than 90% of its changed pixels.** A changed pixel is explained if:
   - (a) it lies inside the base or head box of a *leaf* finding (one that encloses no other finding; container boxes would explain the whole page), or
   - (b) it equals the base pixel displaced by one of the element shifts the structure layer observed: the same content, just moved. For a fractional shift (e.g. 2.6 px), it lies between the 2 px- and 3 px-shifted base pixels in every channel (anti-aliasing blends the two). *(2026-12-10)*
   - (c) it lies outside the area both screenshots cover: one version has no page there, so the difference is the page getting taller, shorter or wider. What caused that is reported elsewhere (moved or removed elements, horizontal overflow). Applies to the layered method only; the pixel-only baseline keeps the stock behavior. *(2026-12-10)*

5. **One cause, one problem.** An occlusion names the covering *layer* (the nearest fixed/absolute/sticky ancestor of the top-most element), not whichever child happened to be hit. An overlap that such an occlusion already explains is dropped. Example: a fixed header covering the product image used to produce six findings on mobile (logo and each nav link "overlapping" the image, plus two occlusions). It now produces one: "product-image covered by header".
6. **The report shows the verdict, not the raw pixel diff.** The third image panel is the head screenshot annotated with flagged findings only (red = new problem, orange = other change). The raw pixel diff, which also marks moved content and its "ghost" at the old position, is kept as a link.

## Evidence (Phase-1 benchmark, 10 samples, oracle intent)

Measured on the same renders before and after decision 4b. The base and head boxes in 4a were added in the same change.

| Layered method | Recall | False-positive findings | Clean PRs flagged |
|---|---|---|---|
| Before (leaf head boxes only) | 12/12 | 41 | 1/4 |
| After (4a + 4b) | 12/12 | 1 | 0/4 |

## Real pages (2026-12-10)

Nine samples on Bootstrap's example pages (011-019) were labeled before the tool's output on them was read. Held out, the layered method scored recall 10/11, 22 false-positive findings, 2/4 clean PRs flagged. Every false positive belonged to one of three classes, now handled by rules 2b, 4b (fractional) and 4c; the one miss was a scoring blind spot (overflowing content lies outside its container's box), fixed by naming the offending elements on the overflow finding (`related_keys`) and matching descendants. After the fixes: 11/11, 0, 0/4 on these (now dev-set) samples, and the synthetic samples went from 1 false positive to 0 with recall unchanged.

## Consequences and risks

- **Rule 1 can hide a bug that is only a move.** If moving something is itself the bug (e.g. the CTA dropped below the fold with no overlap), it is reported only as `info`. Phase 2 can close this gap: invariants compiled from intent ("Buy button stays above the fold") turn such a move into a checked assertion.
- **Rule 4b can explain a real change by coincidence.** If a pixel changes to exactly what a shifted base pixel looks like (e.g. both are plain white background), it is treated as moved. The risk is highest on large, flat areas. This is not measured yet; a sample targeting it should be added.
- **Rule 2b can hide a squeezed element.** An image squashed narrower by a sibling's growth, with no truncation, overflow or overlap, becomes `info` (pinned by a unit test so the cost stays visible).
- **Rule 4b (fractional) is a per-channel interval test.** On an edge between very different colors almost any color lies "between" the two candidates. Only pixels where the two whole-pixel candidates differ are affected (a band about one pixel wide along each moved edge).
- The 90% threshold and the 2px box tolerance are tuning parameters. They were set by reasoning, not fitted to the benchmark, and they must stay fixed while new samples are added so that the benchmark does not overfit.

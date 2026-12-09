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
3. **Inherited style echoes are dropped.** A child finding is dropped when it changed only styles, those changes are a subset of an enclosing finding's style changes, and it sits inside that finding's box.
4. **In the layered method, a pixel region is reported only if the structure/geometry layers explain less than 90% of its changed pixels.** A changed pixel is explained if:
   - (a) it lies inside the base or head box of a *leaf* finding (one that encloses no other finding; container boxes would explain the whole page), or
   - (b) it equals the base pixel displaced by one of the element shifts the structure layer observed: the same content, just moved.

5. **One cause, one problem.** An occlusion names the covering *layer* (the nearest fixed/absolute/sticky ancestor of the top-most element), not whichever child happened to be hit. An overlap that such an occlusion already explains is dropped. Example: a fixed header covering the product image used to produce six findings on mobile (logo and each nav link "overlapping" the image, plus two occlusions). It now produces one: "product-image covered by header".
6. **The report shows the verdict, not the raw pixel diff.** The third image panel is the head screenshot annotated with flagged findings only (red = new problem, orange = other change). The raw pixel diff, which also marks moved content and its "ghost" at the old position, is kept as a link.

## Evidence (Phase-1 benchmark, 10 samples, oracle intent)

Measured on the same renders before and after decision 4b. The base and head boxes in 4a were added in the same change.

| Layered method | Recall | False-positive findings | Clean PRs flagged |
|---|---|---|---|
| Before (leaf head boxes only) | 12/12 | 41 | 1/4 |
| After (4a + 4b) | 12/12 | 1 | 0/4 |

## Consequences and risks

- **Rule 1 can hide a bug that is only a move.** If moving something is itself the bug (e.g. the CTA dropped below the fold with no overlap), it is reported only as `info`. Phase 2 can close this gap: invariants compiled from intent ("Buy button stays above the fold") turn such a move into a checked assertion.
- **Rule 4b can explain a real change by coincidence.** If a pixel changes to exactly what a shifted base pixel looks like (e.g. both are plain white background), it is treated as moved. The risk is highest on large, flat areas. This is not measured yet; a sample targeting it should be added.
- The 90% threshold and the 2px box tolerance are tuning parameters. They were set by reasoning, not fitted to the benchmark, and they must stay fixed while new samples are added so that the benchmark does not overfit.

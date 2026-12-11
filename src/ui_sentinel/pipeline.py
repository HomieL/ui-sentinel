"""Run the whole Phase-1 pipeline for one (base, head) pair.

For each viewport:
  render base -> render head -> structure diff (L1) -> geometry diff (L3)
  -> pixel diff (L2) -> decide which pixel regions L1/L3 already explain.

The same run yields three "methods", so the benchmark can compare them on
identical renders (an ablation, not three separate runs):
  pixel_only  = L2 only (what a classic visual-regression tool reports)
  structural  = L1 + L3
  layered     = L1 + L3 + the L2 regions that L1/L3 did not explain
"""

from __future__ import annotations

import difflib
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from playwright.sync_api import Browser, sync_playwright

from ui_sentinel.annotate import annotate_findings
from ui_sentinel.diff_pixels import PIXEL_CHANNEL_THRESHOLD, diff_screenshots
from ui_sentinel.diff_structure import diff_elements, diff_issues
from ui_sentinel.models import Box, Finding, RenderResult
from ui_sentinel.render import VIEWPORTS, RenderOptions, render_page

METHODS: tuple[str, ...] = ("pixel_only", "structural", "layered")

# A pixel region counts as "explained" by the structure/geometry layers when
# at least this share of its changed pixels lies inside their findings' boxes.
# Tuning parameter; its effect is visible in the benchmark (see docs/adr/0002).
EXPLAINED_PIXEL_SHARE = 0.9


@dataclass
class ViewportDiff:
    viewport_name: str
    base: RenderResult
    head: RenderResult
    structure_findings: list[Finding]
    geometry_findings: list[Finding]
    pixel_findings: list[Finding]           # every pixel region (pixel_only method)
    unexplained_pixel_findings: list[Finding]  # pixel regions L1/L3 did not explain (layered method)
    aria_diff: list[str]
    diff_image_path: str
    changed_pixel_ratio: float
    seconds: float
    # Head screenshot with the layered method's flagged findings drawn on it (annotate.py).
    annotated_image_path: str = ""

    def findings_for(self, method: str) -> list[Finding]:
        if method == "pixel_only":
            return list(self.pixel_findings)
        if method == "structural":
            return self.structure_findings + self.geometry_findings
        if method == "layered":
            return self.structure_findings + self.geometry_findings + self.unexplained_pixel_findings
        raise ValueError(f"unknown method {method!r}; expected one of {METHODS}")


@dataclass
class DiffReport:
    base_location: str
    head_location: str
    noise_controls: bool
    viewports: list[ViewportDiff] = field(default_factory=list)
    seconds: float = 0.0


# At most this many distinct element shifts are tried per region (cost guard).
MAX_SHIFTS_TRIED = 20


def explaining_boxes(findings: list[Finding]) -> list[Box]:
    """Base and head boxes of findings that do not enclose another finding.

    Why leaves only: when a banner is inserted at the top, <body> and <main>
    get "resized" findings whose boxes cover the whole page. If those counted
    as explanations, every pixel change anywhere would be "explained" and the
    pixel layer could never report anything. Leaf findings (the changed
    button, the removed label...) explain only the pixels they actually cover.

    Both boxes count because a changed element alters pixels where it was
    (base) and where it is now (head).
    """
    candidates = [finding for finding in findings if finding.box.area > 0]
    boxes: list[Box] = []
    for finding in candidates:
        encloses_another = any(
            other is not finding and finding.box.contains(other.box) and finding.box != other.box
            for other in candidates
        )
        if encloses_another:
            continue
        boxes.append(finding.box)
        if finding.base_box is not None:
            boxes.append(finding.base_box)
    return boxes


def observed_shifts(findings: list[Finding]) -> list[tuple[float, float]]:
    """Distinct (dx, dy) displacements of elements that exist in both versions, most common first.

    Kept fractional (to 0.01 px): real pages size things in rem/em, so an element
    often moves by e.g. 2.6 px, and its anti-aliased edges then match neither the
    2 px nor the 3 px shifted base (see explained_share, rule b). Shifts that
    bracket the same pair of whole-pixel shifts count as one.
    """
    counts: dict[tuple[int, int, int, int], int] = {}
    representative: dict[tuple[int, int, int, int], tuple[float, float]] = {}
    for finding in findings:
        if finding.base_box is None:
            continue
        dx = round(finding.box.x - finding.base_box.x, 2)
        dy = round(finding.box.y - finding.base_box.y, 2)
        if dx == 0 and dy == 0:
            continue
        bracket = (math.floor(dx), math.ceil(dx), math.floor(dy), math.ceil(dy))
        counts[bracket] = counts.get(bracket, 0) + 1
        representative.setdefault(bracket, (dx, dy))
    ranked = sorted(counts.items(), key=lambda item: -item[1])
    return [representative[bracket] for bracket, _ in ranked][:MAX_SHIFTS_TRIED]


def _shifted(base_pixels: np.ndarray, x0: int, y0: int, x1: int, y1: int, dx: int, dy: int) -> np.ndarray | None:
    """Base pixels displaced by whole pixels (dx, dy), cut to the region; None where the source is off-image."""
    image_height, image_width = base_pixels.shape[:2]
    src_y0, src_y1, src_x0, src_x1 = y0 - dy, y1 - dy, x0 - dx, x1 - dx
    clip_y0, clip_y1 = max(src_y0, 0), min(src_y1, image_height)
    clip_x0, clip_x1 = max(src_x0, 0), min(src_x1, image_width)
    if clip_y1 <= clip_y0 or clip_x1 <= clip_x0:
        return None
    # Where the source falls outside the image there is nothing to compare: -1000 never matches 0-255.
    shifted = np.full((y1 - y0, x1 - x0, base_pixels.shape[2]), -1000, dtype=np.int32)
    shifted[clip_y0 - src_y0: clip_y1 - src_y0, clip_x0 - src_x0: clip_x1 - src_x0] = \
        base_pixels[clip_y0:clip_y1, clip_x0:clip_x1]
    return shifted


def explained_share(
    region: Box,
    mask: np.ndarray,
    base_pixels: np.ndarray,
    head_pixels: np.ndarray,
    boxes: list[Box],
    shifts: list[tuple[float, float]],
    pixel_threshold: int = PIXEL_CHANNEL_THRESHOLD,
    common_size: tuple[int, int] | None = None,
) -> float:
    """Fraction of the region's changed pixels that the structure layer explains.

    A changed pixel is explained when EITHER
      (a) it lies inside the box (base or head) of a leaf structure/geometry finding, OR
      (b) it equals the base pixel displaced by one of the element shifts the
          structure layer observed, i.e. it is the same content, just moved.
      (c) it lies outside `common_size`, the area both screenshots cover: there
          one version has no page at all, so the "difference" is the page getting
          taller/shorter/wider. That is never a defect by itself; what caused it
          is reported elsewhere (moved or removed elements, horizontal overflow).
    Rule (b) is what lets a layout cascade (banner pushes everything down)
    be recognized as "moved", including borders and backgrounds that belong
    to no single changed element. See docs/adr/0002.

    Fractional shifts (rule b): an edge moved by 2.6 px is anti-aliased, so its
    pixels are a blend of the 2 px and the 3 px shifted base. A head pixel is
    explained when every channel lies between those whole-pixel candidates
    (plus the threshold). For a whole-pixel shift this is the plain equality test.

    Boundary (deliberate, found by a property test): when (x - dx, y - dy)
    falls outside the screenshot, there is no base pixel to compare, so the
    pixel is NOT explained by that shift. Being conservative can at worst
    report one extra region; assuming "it moved" could hide a real change.
    """
    # Step 1: cut the region out of the changed-pixel mask.
    x0, y0 = int(region.x), int(region.y)
    x1, y1 = int(region.x + region.w), int(region.y + region.h)
    region_mask = mask[y0:y1, x0:x1]
    changed = int(region_mask.sum())
    if changed == 0:
        return 1.0
    covered = np.zeros_like(region_mask, dtype=bool)

    # Step 2 (rule a): paint every explaining box, clipped to the region.
    for box in boxes:
        if not box.intersects(region):
            continue
        bx0 = max(int(box.x) - x0, 0)
        by0 = max(int(box.y) - y0, 0)
        bx1 = min(int(np.ceil(box.x + box.w)) - x0, region_mask.shape[1])
        by1 = min(int(np.ceil(box.y + box.h)) - y0, region_mask.shape[0])
        if bx1 > bx0 and by1 > by0:
            covered[by0:by1, bx0:bx1] = True

    # Step 3 (rule b): for each observed shift, does head here match base displaced by it?
    head_patch = head_pixels[y0:y1, x0:x1].astype(np.int32)
    for dx, dy in shifts:
        # The whole-pixel shifts that bracket (dx, dy): 1, 2 or 4 candidates.
        candidates = [
            _shifted(base_pixels, x0, y0, x1, y1, int(sx), int(sy))
            for sx in {math.floor(dx), math.ceil(dx)}
            for sy in {math.floor(dy), math.ceil(dy)}
        ]
        if any(candidate is None for candidate in candidates):
            continue
        low = np.minimum.reduce(candidates)
        high = np.maximum.reduce(candidates)
        # -1000 (off-image) in any candidate makes `low` -1000 and the test fail there: conservative.
        inside = (head_patch >= low - pixel_threshold) & (head_patch <= high + pixel_threshold) & (low > -1000)
        covered |= inside.all(axis=2)

    # Step 3b (rule c): outside the area both pages cover.
    if common_size is not None:
        common_height, common_width = common_size
        covered[max(common_height - y0, 0):, :] = True
        covered[:, max(common_width - x0, 0):] = True

    # Step 4: share of changed pixels that are covered.
    return float((region_mask & covered).sum()) / changed


def diff_viewport(
    browser: Browser,
    base_location: str,
    head_location: str,
    viewport_name: str,
    out_dir: Path,
    options: RenderOptions,
) -> ViewportDiff:
    started = time.perf_counter()

    # Step 1: render both versions under identical settings.
    base = render_page(browser, base_location, viewport_name, out_dir / f"{viewport_name}-base.png", options)
    head = render_page(browser, head_location, viewport_name, out_dir / f"{viewport_name}-head.png", options)

    # Step 2: L1 structure and L3 geometry (pure, no browser).
    structure_findings = diff_elements(base.elements, head.elements, viewport_name)
    geometry_findings = diff_issues(base.issues, head.issues, viewport_name)

    # Step 3: L2 pixels.
    pixel_result = diff_screenshots(base.screenshot_path, head.screenshot_path, out_dir / f"{viewport_name}-diff.png")
    pixel_findings = [
        Finding(layer="pixel", kind="pixel_region", severity="warning", viewport_name=viewport_name, box=region,
                detail=f"{region.w:.0f}x{region.h:.0f}px changed region")
        for region in pixel_result.regions
    ]

    # Step 4: which pixel regions are NOT explained by L1/L3? Those are the
    #   visual-only changes (e.g. a background image swap) the DOM cannot see.
    boxes = explaining_boxes(structure_findings + geometry_findings)
    shifts = observed_shifts(structure_findings)
    unexplained = [
        finding for finding in pixel_findings
        if explained_share(finding.box, pixel_result.mask, pixel_result.base_pixels, pixel_result.head_pixels,
                           boxes, shifts, common_size=pixel_result.common_size) < EXPLAINED_PIXEL_SHARE
    ]

    # Step 5: accessibility-tree diff as plain text (evidence for reviewers).
    aria_diff = list(
        difflib.unified_diff(
            base.aria_snapshot.splitlines(), head.aria_snapshot.splitlines(),
            fromfile="base", tofile="head", lineterm="", n=1,
        )
    )

    # Step 6: draw the verdict (layered findings) on the head screenshot for reviewers.
    annotated_path = annotate_findings(
        head.screenshot_path, structure_findings + geometry_findings + unexplained,
        out_dir / f"{viewport_name}-annotated.png",
    )

    return ViewportDiff(
        viewport_name=viewport_name,
        base=base,
        head=head,
        structure_findings=structure_findings,
        geometry_findings=geometry_findings,
        pixel_findings=pixel_findings,
        unexplained_pixel_findings=unexplained,
        aria_diff=aria_diff,
        diff_image_path=pixel_result.diff_image_path,
        changed_pixel_ratio=pixel_result.changed_pixel_count / max(pixel_result.total_pixel_count, 1),
        seconds=time.perf_counter() - started,
        annotated_image_path=str(annotated_path),
    )


def run_diff(
    base_location: str,
    head_location: str,
    out_dir: Path,
    viewport_names: tuple[str, ...] = tuple(VIEWPORTS),
    options: RenderOptions = RenderOptions(),
    browser: Browser | None = None,
) -> DiffReport:
    """Diff base vs head at every viewport. Pass `browser` to reuse one across many runs."""
    report = DiffReport(base_location=base_location, head_location=head_location,
                        noise_controls=options.noise_controls)
    started = time.perf_counter()

    def run_all(active_browser: Browser) -> None:
        for viewport_name in viewport_names:
            report.viewports.append(
                diff_viewport(active_browser, base_location, head_location, viewport_name, out_dir, options)
            )

    if browser is not None:
        run_all(browser)
    else:
        # Launch one browser for all viewports: starting Chromium costs far more than a new context.
        with sync_playwright() as playwright:
            owned_browser = playwright.chromium.launch()
            try:
                run_all(owned_browser)
            finally:
                owned_browser.close()

    report.seconds = time.perf_counter() - started
    return report

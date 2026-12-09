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


def observed_shifts(findings: list[Finding]) -> list[tuple[int, int]]:
    """Distinct (dx, dy) displacements of elements that exist in both versions, most common first."""
    counts: dict[tuple[int, int], int] = {}
    for finding in findings:
        if finding.base_box is None:
            continue
        shift = (round(finding.box.x - finding.base_box.x), round(finding.box.y - finding.base_box.y))
        if shift != (0, 0):
            counts[shift] = counts.get(shift, 0) + 1
    return [shift for shift, _ in sorted(counts.items(), key=lambda item: -item[1])][:MAX_SHIFTS_TRIED]


def explained_share(
    region: Box,
    mask: np.ndarray,
    base_pixels: np.ndarray,
    head_pixels: np.ndarray,
    boxes: list[Box],
    shifts: list[tuple[int, int]],
    pixel_threshold: int = PIXEL_CHANNEL_THRESHOLD,
) -> float:
    """Fraction of the region's changed pixels that the structure layer explains.

    A changed pixel is explained when EITHER
      (a) it lies inside the box (base or head) of a leaf structure/geometry finding, OR
      (b) it equals the base pixel displaced by one of the element shifts the
          structure layer observed, i.e. it is the same content, just moved.
    Rule (b) is what lets a layout cascade (banner pushes everything down)
    be recognized as "moved", including borders and backgrounds that belong
    to no single changed element. See docs/adr/0002.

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

    # Step 3 (rule b): for each observed shift, does head here == base at (x - dx, y - dy)?
    head_patch = head_pixels[y0:y1, x0:x1]
    image_height, image_width = base_pixels.shape[:2]
    for dx, dy in shifts:
        # Source rectangle in base, clipped to the image.
        src_y0, src_y1 = y0 - dy, y1 - dy
        src_x0, src_x1 = x0 - dx, x1 - dx
        clip_y0, clip_y1 = max(src_y0, 0), min(src_y1, image_height)
        clip_x0, clip_x1 = max(src_x0, 0), min(src_x1, image_width)
        if clip_y1 <= clip_y0 or clip_x1 <= clip_x0:
            continue
        # Where the shifted source falls outside the image, there is nothing to compare: leave uncovered.
        shifted_base = np.full_like(head_patch, -1000)  # -1000 can never match a 0-255 pixel
        shifted_base[clip_y0 - src_y0: clip_y1 - src_y0, clip_x0 - src_x0: clip_x1 - src_x0] = \
            base_pixels[clip_y0:clip_y1, clip_x0:clip_x1]
        covered |= np.abs(head_patch - shifted_base).max(axis=2) <= pixel_threshold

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
                           boxes, shifts) < EXPLAINED_PIXEL_SHARE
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

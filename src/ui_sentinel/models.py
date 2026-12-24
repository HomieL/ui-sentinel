"""Plain data classes shared by every stage of the pipeline.

Why a separate module: render, diff, check and report code all pass these
objects around. Keeping them in one place, with no logic, means each stage
can be read and tested on its own.

All coordinates are CSS pixels in *document* space (x, y measured from the
top-left of the page, not of the viewport), because we take full-page
screenshots and need element boxes and screenshot pixels to line up.
With device_scale_factor=1 (see render.py), 1 CSS px == 1 screenshot px.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Box:
    """An axis-aligned rectangle: x, y = top-left corner; w, h = size."""

    x: float
    y: float
    w: float
    h: float

    @property
    def area(self) -> float:
        return max(self.w, 0.0) * max(self.h, 0.0)

    def intersection_area(self, other: "Box") -> float:
        # Step 1: find the overlapping span on each axis.
        overlap_w = min(self.x + self.w, other.x + other.w) - max(self.x, other.x)
        overlap_h = min(self.y + self.h, other.y + other.h) - max(self.y, other.y)
        # Step 2: no overlap on either axis means no overlap at all.
        if overlap_w <= 0 or overlap_h <= 0:
            return 0.0
        return overlap_w * overlap_h

    def intersects(self, other: "Box") -> bool:
        return self.intersection_area(other) > 0

    def expanded(self, margin: float) -> "Box":
        """Grow the box by `margin` px on every side (used for tolerant containment)."""
        return Box(self.x - margin, self.y - margin, self.w + 2 * margin, self.h + 2 * margin)

    def contains(self, other: "Box") -> bool:
        """True if `other` lies completely inside this box."""
        return (
            other.x >= self.x
            and other.y >= self.y
            and other.x + other.w <= self.x + self.w
            and other.y + other.h <= self.y + self.h
        )


@dataclass
class ElementSnapshot:
    """What we record about one DOM element in one render.

    `key` is how we match the same element between base and head:
      - "testid=<value>" if the element has data-testid (most stable)
      - "#<id>" if it has an id
      - otherwise a DOM path like "body>main:nth-of-type(1)>div:nth-of-type(2)"
    DOM paths break when siblings are inserted before an element. That is a
    known v0 limitation; it shows up as removed+added pairs in the diff.
    """

    key: str
    tag: str
    own_text: str               # text of the element's direct text-node children only (avoids double counting parent+child)
    box: Box
    visible: bool
    styles: dict[str, str]      # a fixed subset of computed styles (see render.py STYLE_PROPERTIES)
    attributes: dict[str, str]  # a fixed subset of attributes that affect accessibility/interaction
    is_truncated: bool          # content is clipped by overflow:hidden/clip (text cut off)
    parent_key: str | None = None  # key of the parent element; None for children of <body>


@dataclass
class PageIssue:
    """A defect found by a geometric / accessibility check on ONE render.

    Issues are compared between base and head; only issues that are new in
    head are reported, so pre-existing problems on base are not blamed on the PR.
    """

    kind: Literal["text_truncated", "elements_overlap", "element_occluded", "horizontal_overflow", "a11y_violation"]
    # Element key(s) involved. Sorted for overlaps so (a,b) == (b,a);
    # for occlusion the order is (covered element, covering element);
    # for a11y violations it is (element, "axe:<rule id>").
    keys: tuple[str, ...]
    box: Box               # where it is, for evidence and for evaluation matching
    detail: str = ""
    # Elements involved that are NOT part of the identity, e.g. the elements that make
    # the page overflow (the identity is just "page"). For evidence and evaluation matching.
    related_keys: tuple[str, ...] = ()

    @property
    def identity(self) -> tuple[str, tuple[str, ...]]:
        """What makes two issues 'the same issue' across base and head."""
        return (self.kind, self.keys)


@dataclass
class RenderResult:
    """Everything one render of one page at one viewport produced."""

    viewport_name: str
    viewport_width: int
    viewport_height: int
    screenshot_path: str
    aria_snapshot: str                  # Playwright's YAML-like accessibility tree text
    elements: list[ElementSnapshot]
    issues: list[PageIssue]
    page_width: int                     # document scrollWidth
    page_height: int                    # document scrollHeight


FindingLayer = Literal["structure", "geometry", "pixel"]
Severity = Literal["info", "warning", "error"]


@dataclass
class Finding:
    """One difference between base and head that we report.

    layer:    which detection layer produced it (used for the ablation table)
    severity: "info" findings are shown in the report but do not count as
              flagged problems (e.g. an element that only moved because
              something above it grew; see docs/adr/0002).
    """

    layer: FindingLayer
    kind: str
    severity: Severity
    viewport_name: str
    box: Box                      # where it is in head (or in base, for removed elements)
    keys: tuple[str, ...] = ()
    detail: str = ""
    evidence: dict[str, str] = field(default_factory=dict)
    # For an element present in both versions: where it was in base. Needed
    # because a moved element changes pixels at BOTH its old and new spot.
    base_box: Box | None = None
    # Other elements involved but not the finding's subject (see PageIssue.related_keys).
    related_keys: tuple[str, ...] = ()

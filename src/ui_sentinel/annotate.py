"""Draw the pipeline's verdict onto the head screenshot.

Why this exists: the raw pixel diff image shows every changed pixel,
including content that merely moved (and "ghosts" of where it used to be).
It is the pixel layer's view, not the tool's conclusion. The annotated image
shows only what the reader should look at:

  red box    = new problem (geometry / accessibility layer: truncation, overlap, ...)
  orange box = other flagged change (structure change, or a pixel change nothing explains)
  nothing    = "info" findings (moved only, containers resized by their children)
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ui_sentinel.models import Finding

PROBLEM_COLOR = (220, 38, 38)   # red
CHANGE_COLOR = (234, 140, 0)    # orange
BOX_LINE_WIDTH = 3
LABEL_TEXT_COLOR = (255, 255, 255)


def _rects_intersect(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """(left, top, right, bottom) rectangles: True if they share any area."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def annotation_color(finding: Finding) -> tuple[int, int, int] | None:
    """Which color to draw a finding in, or None to not draw it."""
    if finding.severity == "info":
        return None
    if finding.layer == "geometry":
        return PROBLEM_COLOR
    return CHANGE_COLOR


def annotate_findings(head_screenshot: str, findings: list[Finding], out_path: Path) -> Path:
    """Write a copy of the head screenshot with boxes and labels for flagged findings."""
    image = Image.open(head_screenshot).convert("RGB")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()

    # Step 1: draw changes first and problems last, so a red box is never hidden under an orange one.
    drawable = [(finding, annotation_color(finding)) for finding in findings]
    drawable = [(finding, color) for finding, color in drawable if color is not None]
    drawable.sort(key=lambda item: item[1] == PROBLEM_COLOR)
    placed_labels: list[tuple[int, int, int, int]] = []  # label rectangles already drawn

    for finding, color in drawable:
        # Step 2: the box, grown by the line width so it surrounds the element instead of covering its edge.
        box = finding.box
        left = int(box.x) - BOX_LINE_WIDTH
        top = int(box.y) - BOX_LINE_WIDTH
        right = int(box.x + box.w) + BOX_LINE_WIDTH
        bottom = int(box.y + box.h) + BOX_LINE_WIDTH
        draw.rectangle((left, top, right, bottom), outline=color, width=BOX_LINE_WIDTH)

        # Step 3: a label above the box; if that spot is off the image or would
        #   cover an earlier label, put it below the box instead.
        label = finding.kind.replace("_", " ")
        text_left, text_top, text_right, text_bottom = draw.textbbox((0, 0), label, font=font)
        label_width = text_right - text_left + 6
        label_height = text_bottom - text_top + 4
        label_rect = (left, top - label_height, left + label_width, top)
        if label_rect[1] < 0 or any(_rects_intersect(label_rect, other) for other in placed_labels):
            label_rect = (left, bottom, left + label_width, bottom + label_height)
        placed_labels.append(label_rect)
        draw.rectangle(label_rect, fill=color)
        draw.text((label_rect[0] + 3, label_rect[1] + 1), label, fill=LABEL_TEXT_COLOR, font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path)
    return out_path

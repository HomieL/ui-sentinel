from PIL import Image

from ui_sentinel.annotate import CHANGE_COLOR, PROBLEM_COLOR, annotate_findings, annotation_color
from ui_sentinel.models import Box, Finding


def finding(layer, severity, box):
    return Finding(layer=layer, kind="text_truncated", severity=severity, viewport_name="mobile", box=box)


def test_colors_by_verdict():
    assert annotation_color(finding("geometry", "error", Box(0, 0, 1, 1))) == PROBLEM_COLOR
    assert annotation_color(finding("structure", "warning", Box(0, 0, 1, 1))) == CHANGE_COLOR
    assert annotation_color(finding("pixel", "warning", Box(0, 0, 1, 1))) == CHANGE_COLOR
    # Moved-only / container findings are not drawn at all.
    assert annotation_color(finding("structure", "info", Box(0, 0, 1, 1))) is None


def test_second_label_moves_below_its_box_instead_of_covering_the_first(tmp_path):
    head = tmp_path / "head.png"
    Image.new("RGB", (300, 300), "white").save(head)
    # Two boxes side by side at the same height: both labels want the same strip above them.
    out = annotate_findings(str(head), [
        finding("geometry", "error", Box(20, 100, 40, 20)),
        finding("geometry", "error", Box(70, 100, 40, 20)),
    ], tmp_path / "annotated.png")
    image = Image.open(out).convert("RGB")
    # The second box's label is drawn just below it (box bottom 120 + line width 3 => y 123+).
    assert image.getpixel((70, 126)) == PROBLEM_COLOR


def test_problem_box_is_drawn_and_info_box_is_not(tmp_path):
    head = tmp_path / "head.png"
    Image.new("RGB", (200, 200), "white").save(head)
    out = annotate_findings(str(head), [
        finding("geometry", "error", Box(50, 100, 40, 20)),
        finding("structure", "info", Box(120, 150, 40, 20)),
    ], tmp_path / "annotated.png")
    image = Image.open(out).convert("RGB")
    # Left edge of the problem box (box x=50 minus line width 3 => x=47..49), mid-height.
    assert image.getpixel((48, 110)) == PROBLEM_COLOR
    # Where the info box would be: untouched white.
    assert image.getpixel((118, 160)) == (255, 255, 255)
    # The original screenshot is not modified.
    assert Image.open(head).convert("RGB").getpixel((48, 110)) == (255, 255, 255)

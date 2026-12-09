"""report.py: the JSON and Markdown outputs, built from a hand-made report (no browser)."""

import json

from helpers import element

from ui_sentinel.models import Box, Finding, RenderResult
from ui_sentinel.pipeline import DiffReport, ViewportDiff
from ui_sentinel.report import write_report


def make_report(tmp_path):
    def render(name):
        return RenderResult(viewport_name="mobile", viewport_width=390, viewport_height=844,
                            screenshot_path=str(tmp_path / f"mobile-{name}.png"), aria_snapshot="",
                            elements=[element("testid=price")], issues=[], page_width=390, page_height=844)

    problem = Finding(layer="geometry", kind="text_truncated", severity="error", viewport_name="mobile",
                      box=Box(24, 440, 57, 32), keys=("testid=price",), detail="content clipped by overflow")
    moved = Finding(layer="structure", kind="moved", severity="info", viewport_name="mobile",
                    box=Box(0, 660, 390, 60), keys=("testid=footer",), detail="position: (0,721) -> (0,660)")
    viewport = ViewportDiff(viewport_name="mobile", base=render("base"), head=render("head"),
                            structure_findings=[moved], geometry_findings=[problem], pixel_findings=[],
                            unexplained_pixel_findings=[], aria_diff=["-  - button \"Add to wishlist\"", "+  - button"],
                            diff_image_path=str(tmp_path / "mobile-diff.png"), changed_pixel_ratio=0.01, seconds=1.2,
                            annotated_image_path=str(tmp_path / "mobile-annotated.png"))
    return DiffReport(base_location="base.html", head_location="head.html", noise_controls=True,
                      viewports=[viewport], seconds=1.2)


def test_markdown_embeds_screenshots_side_by_side_with_relative_paths(tmp_path):
    _, markdown_path = write_report(make_report(tmp_path), tmp_path)
    markdown = markdown_path.read_text(encoding="utf-8")
    # Relative paths, so the report folder can be moved or attached as-is.
    for name in ("mobile-base.png", "mobile-head.png", "mobile-annotated.png"):
        assert f'<img src="{name}"' in markdown
    # The raw pixel diff is linked as evidence but not shown as a panel (it also marks moved content).
    assert '<img src="mobile-diff.png"' not in markdown
    assert "(mobile-diff.png)" in markdown


def test_markdown_puts_problems_first_and_collapses_moves(tmp_path):
    _, markdown_path = write_report(make_report(tmp_path), tmp_path)
    markdown = markdown_path.read_text(encoding="utf-8")
    problems_at = markdown.index("### New problems (1)")
    assert markdown.index("**text_truncated** `testid=price`") > problems_at
    assert "<details><summary>Moved only (1)</summary>" in markdown
    assert "```diff" in markdown  # accessibility tree diff is included as evidence


def test_json_contains_every_finding_list(tmp_path):
    json_path, _ = write_report(make_report(tmp_path), tmp_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    [viewport] = data["viewports"]
    assert viewport["geometry_findings"][0]["keys"] == ["testid=price"]
    assert viewport["structure_findings"][0]["severity"] == "info"

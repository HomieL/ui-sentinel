"""Tests that launch a real Chromium. Run all tests: pytest; skip these: pytest -m "not browser"."""

from pathlib import Path

import pytest
from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

from ui_sentinel.render import RenderOptions, render_page

pytestmark = pytest.mark.browser

NOISY_PAGE = Path(__file__).resolve().parents[1] / "benchmark" / "noise" / "noisy-page.html"

PAGE_WITH_DEFECTS = """<!DOCTYPE html><html><head><style>
  body { margin: 0; font: 16px Arial, sans-serif; }
  .clip { width: 40px; overflow: hidden; white-space: nowrap; }
  .a { position: absolute; top: 100px; left: 10px; }
  .b { position: absolute; top: 105px; left: 15px; }
</style></head><body>
  <div class="clip" data-testid="clipped">A very long label</div>
  <span class="a" data-testid="first">First</span>
  <span class="b" data-testid="second">Second</span>
  <button data-testid="icon-only"><svg width="10" height="10"></svg></button>
  <button data-testid="named">Save</button>
</body></html>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        launched = playwright.chromium.launch()
        yield launched
        launched.close()


def test_collector_finds_truncation_and_covered_text(browser, tmp_path):
    page_path = tmp_path / "page.html"
    page_path.write_text(PAGE_WITH_DEFECTS, encoding="utf-8")
    result = render_page(browser, str(page_path), "desktop", tmp_path / "shot.png")
    issues = {(issue.kind, issue.keys) for issue in result.issues}
    assert ("text_truncated", ("testid=clipped",)) in issues
    # "Second" is painted on top of "First": reported once, as an occlusion with the cover named...
    assert ("element_occluded", ("testid=first", "testid=second")) in issues
    # ...and not a second time as an overlap of the same pair.
    assert ("elements_overlap", ("testid=first", "testid=second")) not in issues


def test_overlap_is_still_reported_when_no_occlusion_explains_it(browser, tmp_path):
    # A thin 6px overlap between two boxes: the occlusion sample points (center
    # and corners inset by 3px) do not land in it, so the overlap check reports it.
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body style="margin:0">
      <img data-testid="left" style="position:absolute;left:0;top:0;width:100px;height:100px;background:#ccc">
      <img data-testid="right" style="position:absolute;left:94px;top:40px;width:100px;height:20px;background:#999">
      </body></html>""")
    issues = {(issue.kind, issue.keys) for issue in result.issues}
    assert ("elements_overlap", ("testid=left", "testid=right")) in issues


def test_content_under_a_fixed_header_is_one_issue_naming_the_header(browser, tmp_path):
    # The logo text inside the header is what elementFromPoint hits, but the
    # cover is the header; and "logo overlaps image" is the same problem.
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body style="margin:0;font:20px Arial">
      <header data-testid="header" style="position:fixed;top:0;left:0;right:0;height:60px;background:#fff">
        <div data-testid="logo" style="padding:20px 10px">Lumen &amp; Co.</div></header>
      <div data-testid="image" role="img" aria-label="lamp" style="margin-top:30px;height:200px;background:#999"></div>
      </body></html>""")
    issues = {(issue.kind, issue.keys) for issue in result.issues}
    assert ("element_occluded", ("testid=image", "testid=header")) in issues
    assert not any(kind == "elements_overlap" for kind, _ in issues)
    assert not any(kind == "element_occluded" and keys[1] == "testid=logo" for kind, keys in issues)


def render_html(browser, tmp_path, html, viewport="desktop"):
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    return render_page(browser, str(page_path), viewport, tmp_path / "shot.png")


def test_clipped_text_does_not_count_as_overlapping_its_neighbor(browser, tmp_path):
    # The full text "$1,299.99" would reach under the button, but overflow:hidden
    # cuts it off, so nothing visible overlaps (regression test for the Range-width bug).
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body style="margin:0;font:28px Arial">
      <div style="display:flex;width:200px">
        <span data-testid="price" style="min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">$1,299.99</span>
        <button data-testid="buy" style="flex:0 0 150px">Buy</button>
      </div></body></html>""")
    kinds = {(issue.kind, issue.keys) for issue in result.issues}
    assert ("text_truncated", ("testid=price",)) in kinds
    assert not any(kind in ("elements_overlap", "element_occluded") for kind, _ in kinds)


def test_fixed_header_covering_a_title_is_reported_as_occlusion(browser, tmp_path):
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body style="margin:0;font:16px Arial">
      <header data-testid="header" style="position:fixed;top:0;left:0;right:0;height:60px;background:#fff"></header>
      <h1 data-testid="title" style="margin:20px 0 0">Hidden title</h1></body></html>""")
    occlusions = {issue.keys for issue in result.issues if issue.kind == "element_occluded"}
    assert ("testid=title", "testid=header") in occlusions


def test_transparent_and_zero_size_elements_are_not_visible(browser, tmp_path):
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body>
      <div data-testid="ghost" style="opacity:0">invisible</div>
      <div data-testid="empty" style="width:0;height:0;overflow:hidden">x</div>
      <div data-testid="hidden" style="visibility:hidden">x</div>
      <div data-testid="shown">visible</div></body></html>""")
    visible = {e.key: e.visible for e in result.elements}
    assert visible == {**visible, "testid=ghost": False, "testid=empty": False,
                       "testid=hidden": False, "testid=shown": True}


def test_recorded_styles_are_the_page_own_not_rewritten_by_stabilization(browser, tmp_path):
    # Regression test: Argos's stabilizeSticky turned position:fixed into "absolute".
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body>
      <header data-testid="header" style="position:fixed;top:0">Menu</header>
      <nav data-testid="tabs" style="position:sticky;top:0">Tabs</nav></body></html>""")
    positions = {e.key: e.styles["position"] for e in result.elements}
    assert positions["testid=header"] == "fixed"
    assert positions["testid=tabs"] == "sticky"


def test_page_wider_than_viewport_is_reported_with_the_offending_element(browser, tmp_path):
    result = render_html(browser, tmp_path, """<!DOCTYPE html><html><body style="margin:0">
      <div data-testid="wide" style="width:600px;height:20px;background:#eee"></div></body></html>""",
                         viewport="mobile")
    [overflow] = [issue for issue in result.issues if issue.kind == "horizontal_overflow"]
    assert "testid=wide" in overflow.detail
    assert result.page_width == 600


def test_axe_violations_are_mapped_to_element_keys(browser, tmp_path):
    page_path = tmp_path / "page.html"
    page_path.write_text(PAGE_WITH_DEFECTS, encoding="utf-8")
    result = render_page(browser, str(page_path), "desktop", tmp_path / "shot.png")
    a11y = {issue.keys for issue in result.issues if issue.kind == "a11y_violation"}
    # axe-core's button-name rule: the icon-only button has no accessible name...
    assert ("testid=icon-only", "axe:button-name") in a11y
    # ...and the button with visible text does.
    assert not any(keys[0] == "testid=named" for keys in a11y)


def test_axe_reports_low_contrast_text(browser, tmp_path):
    page_path = tmp_path / "contrast.html"
    page_path.write_text(
        '<!DOCTYPE html><html lang="en"><head><title>t</title></head><body><main>'
        '<p data-testid="faint" style="color:#ddd;background:#fff">Hard to read</p>'
        '<p data-testid="clear" style="color:#111;background:#fff">Easy to read</p></main></body></html>',
        encoding="utf-8",
    )
    result = render_page(browser, str(page_path), "desktop", tmp_path / "shot.png")
    a11y = {issue.keys for issue in result.issues if issue.kind == "a11y_violation"}
    assert ("testid=faint", "axe:color-contrast") in a11y
    assert ("testid=clear", "axe:color-contrast") not in a11y


def test_text_caret_is_hidden_in_screenshots(browser, tmp_path):
    # Two renders of a focused input must be pixel-identical: the blinking caret
    # would otherwise be captured on or off at random. NOTE: Playwright's
    # caret="hide" and Argos's hideCarets both do this, so this test does not
    # prove Argos runs; test_render_server.py has the test that does.
    page_path = tmp_path / "caret.html"
    page_path.write_text('<!DOCTYPE html><html><body><input autofocus value="abc"></body></html>', encoding="utf-8")
    shots = [render_page(browser, str(page_path), "desktop", tmp_path / f"{i}.png").screenshot_path for i in range(3)]
    images = [Image.open(path).convert("RGB") for path in shots]
    assert all(ImageChops.difference(images[0], other).getbbox() is None for other in images[1:])


def test_noise_controls_make_two_renders_of_the_noisy_page_identical(browser, tmp_path):
    first = render_page(browser, str(NOISY_PAGE), "desktop", tmp_path / "1.png", RenderOptions(noise_controls=True))
    second = render_page(browser, str(NOISY_PAGE), "desktop", tmp_path / "2.png", RenderOptions(noise_controls=True))
    difference = ImageChops.difference(Image.open(first.screenshot_path).convert("RGB"),
                                       Image.open(second.screenshot_path).convert("RGB"))
    assert difference.getbbox() is None, "screenshots differ despite noise controls"
    texts = lambda r: {e.key: e.own_text for e in r.elements}  # noqa: E731
    assert texts(first) == texts(second)

"""Metamorphic tests on real renders: relations that must hold without knowing the right answer.

No labels are needed, so these check the whole pipeline (render + all layers)
on every benchmark page, including pages nobody hand-checked for these cases.
"""

from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from ui_sentinel.benchmark import build_head, load_samples
from ui_sentinel.pipeline import run_diff

pytestmark = [pytest.mark.e2e, pytest.mark.browser]

REPO = Path(__file__).resolve().parents[2]
SAMPLES = load_samples(REPO / "benchmark" / "samples")
BASE_PAGE = REPO / "benchmark" / "pages" / "product.html"
ALL_PAGES = [BASE_PAGE] + [build_head(sample) for sample in SAMPLES]


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        launched = playwright.chromium.launch()
        yield launched
        launched.close()


def flagged(report, method="layered"):
    return [f for v in report.viewports for f in v.findings_for(method) if f.severity != "info"]


@pytest.mark.parametrize("page", ALL_PAGES, ids=lambda p: p.parent.name)
def test_any_page_compared_with_itself_reports_nothing(browser, tmp_path, page):
    report = run_diff(str(page), str(page), tmp_path, browser=browser)
    # Every layer, including the raw pixel layer, must be silent.
    assert flagged(report, "layered") == []
    assert flagged(report, "pixel_only") == []


def test_adding_an_invisible_element_reports_nothing(browser, tmp_path):
    html = BASE_PAGE.read_text(encoding="utf-8")
    head = tmp_path / "with-hidden.html"
    head.write_text(html.replace("</body>", '<div data-testid="secret" style="display:none">hidden</div>\n</body>'),
                    encoding="utf-8")
    report = run_diff(str(BASE_PAGE), str(head), tmp_path / "out", browser=browser)
    assert flagged(report, "layered") == []


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: s.sample_id)
def test_a_new_problem_is_not_also_new_in_the_reverse_direction(browser, tmp_path, sample):
    forward = run_diff(str(sample.base_path), str(sample.head_path), tmp_path / "fwd", browser=browser)
    backward = run_diff(str(sample.head_path), str(sample.base_path), tmp_path / "bwd", browser=browser)
    for fwd, bwd in zip(forward.viewports, backward.viewports):
        new_forward = {(f.kind, f.keys) for f in fwd.geometry_findings}
        new_backward = {(f.kind, f.keys) for f in bwd.geometry_findings}
        # A problem introduced by the PR is "fixed" when the PR is reverted, never "introduced" again.
        assert not new_forward & new_backward, (fwd.viewport_name, new_forward & new_backward)

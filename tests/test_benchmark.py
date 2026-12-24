from pathlib import Path

import pytest

from ui_sentinel.benchmark import apply_edits, load_samples

SAMPLES_ROOT = Path(__file__).resolve().parents[1] / "benchmark" / "samples"


def test_apply_edits_replaces_exactly_once():
    assert apply_edits("a b c", [{"old": "b", "new": "B"}]) == "a B c"


def test_apply_edits_rejects_missing_and_ambiguous_text():
    with pytest.raises(ValueError, match="0 times"):
        apply_edits("a b c", [{"old": "z", "new": "Z"}])
    with pytest.raises(ValueError, match="2 times"):
        apply_edits("b b", [{"old": "b", "new": "B"}])


def test_every_sample_is_well_formed_and_its_edits_apply():
    samples = load_samples(SAMPLES_ROOT)
    assert len(samples) >= 10
    for sample in samples:
        base_html = sample.base_path.read_text(encoding="utf-8")
        head_html = apply_edits(base_html, sample.edits)
        assert head_html != base_html, sample.sample_id
        assert sample.intended_elements, f"{sample.sample_id} has no intended elements"
        for regression in sample.regressions:
            assert set(regression.viewports) <= {"desktop", "tablet", "mobile"}, sample.sample_id
            # Labeled elements must exist in the page, or the label can never be matched.
            # Cheap text check for testid labels; DOM-path labels (real pages without
            # testids) are checked against an actual render in test_labels_name_rendered_elements.
            if regression.element.startswith("testid="):
                testid = regression.element.removeprefix("testid=")
                assert f'data-testid="{testid}"' in head_html, f"{sample.sample_id}: {regression.element}"


@pytest.mark.browser
def test_labels_name_rendered_elements(tmp_path):
    """Every labeled key (intended or regression) is an element the collector actually reports.

    Guards against typos in long DOM-path keys and against a change to the key
    algorithm silently orphaning labels (an orphaned label can never be matched,
    which would quietly lower recall or turn intended changes into false positives).
    """
    from playwright.sync_api import sync_playwright

    from ui_sentinel.benchmark import build_head
    from ui_sentinel.render import render_page

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for sample in load_samples(SAMPLES_ROOT):
            head = build_head(sample)
            viewports = {"desktop"} | {v for r in sample.regressions for v in r.viewports}
            for viewport in sorted(viewports):
                keys = set()
                for side, location in (("base", sample.base_path), ("head", head)):
                    render = render_page(browser, location.resolve().as_uri(), viewport,
                                         tmp_path / f"{sample.sample_id}-{viewport}-{side}.png")
                    keys |= {element.key for element in render.elements}
                labeled = set(sample.intended_elements) | {
                    r.element for r in sample.regressions if viewport in r.viewports}
                assert labeled <= keys, (sample.sample_id, viewport, sorted(labeled - keys))
        browser.close()

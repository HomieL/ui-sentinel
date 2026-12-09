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
            testid = regression.element.removeprefix("testid=")
            assert f'data-testid="{testid}"' in head_html, f"{sample.sample_id}: {regression.element}"

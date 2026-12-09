"""Scoring rules from evaluation.py, checked on hand-built reports (no browser)."""

from pathlib import Path

from helpers import element

from ui_sentinel.benchmark import LabeledRegression, Sample
from ui_sentinel.evaluation import score_sample, summarize
from ui_sentinel.models import Box, Finding, RenderResult
from ui_sentinel.pipeline import DiffReport, ViewportDiff


def render(elements):
    return RenderResult(viewport_name="mobile", viewport_width=390, viewport_height=844, screenshot_path="",
                        aria_snapshot="", elements=elements, issues=[], page_width=390, page_height=844)


def finding(layer, kind, box, keys=(), severity="warning"):
    return Finding(layer=layer, kind=kind, severity=severity, viewport_name="mobile", box=box, keys=keys)


BUTTON = Box(100, 400, 120, 46)
PRICE = Box(24, 400, 60, 32)
FOOTER = Box(0, 700, 390, 60)


def make_report(structure=(), geometry=(), pixel=(), unexplained=()):
    page = render([element("testid=buy-button", box=tuple(vars(BUTTON).values())),
                   element("testid=price", box=tuple(vars(PRICE).values())),
                   element("testid=footer", box=tuple(vars(FOOTER).values()))])
    viewport = ViewportDiff(viewport_name="mobile", base=page, head=page,
                            structure_findings=list(structure), geometry_findings=list(geometry),
                            pixel_findings=list(pixel), unexplained_pixel_findings=list(unexplained),
                            aria_diff=[], diff_image_path="", changed_pixel_ratio=0.0, seconds=1.0)
    return DiffReport(base_location="b", head_location="h", noise_controls=True, viewports=[viewport], seconds=1.0)


def make_sample(regressions):
    return Sample(sample_id="s", directory=Path("."), base_path=Path("b"), head_path=Path("h"), intent="",
                  edits=[], intended_elements=["testid=buy-button"], regressions=regressions)


def test_change_on_intended_element_is_intended_and_geometry_defect_is_a_hit():
    sample = make_sample([LabeledRegression("text_truncated", "testid=price", ["mobile"])])
    report = make_report(
        structure=[finding("structure", "style_changed", BUTTON, ("testid=buy-button",))],
        geometry=[finding("geometry", "text_truncated", PRICE, ("testid=price",), "error")],
    )
    score = score_sample(sample, report)
    outcomes = sorted(s.outcome for s in score.scored["structural"])
    assert outcomes == ["hit", "intended"]
    assert score.hits["structural"] == [("testid=price", "mobile")]


def test_geometry_defect_on_intended_element_is_never_explained_by_intent():
    sample = make_sample([LabeledRegression("unnamed_control", "testid=buy-button", ["mobile"])])
    report = make_report(
        geometry=[finding("geometry", "unnamed_control", BUTTON, ("testid=buy-button",), "error")],
        pixel=[finding("pixel", "pixel_region", BUTTON)],
    )
    score = score_sample(sample, report)
    assert [s.outcome for s in score.scored["structural"]] == ["hit"]
    # The pixel region on the same element looks like the requested change: no hit for pixel_only.
    assert [s.outcome for s in score.scored["pixel_only"]] == ["intended"]
    assert score.hits["pixel_only"] == []


def test_unmatched_finding_is_false_positive_and_info_is_ignored():
    sample = make_sample([])
    report = make_report(
        structure=[finding("structure", "moved", FOOTER, ("testid=footer",), "info")],
        pixel=[finding("pixel", "pixel_region", FOOTER)],
    )
    score = score_sample(sample, report)
    assert score.scored["structural"] == []
    assert [s.outcome for s in score.scored["pixel_only"]] == ["false_positive"]
    summary = summarize([score])
    assert summary["pixel_only"]["clean_prs_flagged"] == 1
    assert summary["structural"]["clean_prs_flagged"] == 0


# ---- added after mutation testing: recall math, box matching and base/head union were not pinned ----

from ui_sentinel.evaluation import element_box, finding_is_on


def test_element_box_is_the_union_of_its_base_and_head_boxes():
    base = render([element("testid=btn", box=(10, 20, 30, 40))])
    head = render([element("testid=btn", box=(50, 100, 20, 10))])
    assert element_box("testid=btn", head, base) == Box(10, 20, 60, 90)   # x 10..70, y 20..110
    assert element_box("testid=missing", head, base) is None
    hidden = render([element("testid=btn", box=(0, 0, 5, 5), visible=False)])
    assert element_box("testid=btn", hidden, base) == Box(10, 20, 30, 40)  # invisible side ignored


def test_finding_matches_by_box_only_when_at_least_half_of_it_lies_on_the_element():
    element_area = Box(0, 0, 100, 100)
    half_on = Finding(layer="pixel", kind="pixel_region", severity="warning", viewport_name="m", box=Box(50, 0, 100, 10))
    less = Finding(layer="pixel", kind="pixel_region", severity="warning", viewport_name="m", box=Box(51, 0, 100, 10))
    assert finding_is_on(half_on, "testid=x", element_area)      # exactly 50%: on
    assert not finding_is_on(less, "testid=x", element_area)     # 49%: not on
    assert not finding_is_on(half_on, "testid=x", None)          # unknown element location: not on
    empty = Finding(layer="pixel", kind="pixel_region", severity="warning", viewport_name="m", box=Box(10, 10, 0, 0))
    assert not finding_is_on(empty, "testid=x", element_area)    # zero-area finding never matches by box


def test_summary_reports_recall_and_timing_values():
    sample = make_sample([LabeledRegression("text_truncated", "testid=price", ["mobile"]),
                          LabeledRegression("element_occluded", "testid=footer", ["mobile"])])
    report = make_report(geometry=[finding("geometry", "text_truncated", PRICE, ("testid=price",), "error")])
    score = score_sample(sample, report)
    assert score.expected == [("testid=price", "mobile"), ("testid=footer", "mobile")]
    summary = summarize([score])
    assert summary["structural"]["recall"] == 0.5
    assert (summary["structural"]["hits"], summary["structural"]["expected"]) == (1, 2)
    assert summary["seconds_per_sample"]["mean"] == 1.0 and summary["seconds_per_sample"]["max"] == 1.0
    assert summarize([])["seconds_per_sample"]["mean"] is None


def test_a_finding_on_an_intended_element_is_not_also_counted_as_a_hit_elsewhere():
    sample = make_sample([LabeledRegression("text_truncated", "testid=price", ["mobile"])])
    report = make_report(structure=[finding("structure", "style_changed", BUTTON, ("testid=buy-button",)),
                                    finding("structure", "moved", FOOTER, ("testid=footer",), "info"),
                                    finding("structure", "text_changed", PRICE, ("testid=price",))])
    outcomes = [s.outcome for s in score_sample(sample, report).scored["structural"]]
    assert outcomes == ["intended", "hit"]    # info skipped, later findings still scored

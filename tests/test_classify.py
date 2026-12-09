"""classify.py rules on hand-built inputs (no browser)."""

from helpers import element

from ui_sentinel.classify import classify_viewport
from ui_sentinel.models import Box, Finding, RenderResult
from ui_sentinel.pipeline import ViewportDiff
from ui_sentinel.verify import CheckOutcome, CheckResult

BUTTON = Box(100, 400, 120, 46)
PRICE = Box(24, 400, 60, 32)
FOOTER = Box(0, 700, 390, 60)


def outcome(passed, box=BUTTON, message=""):
    return CheckOutcome(passed=passed, message=message, target_found=box is not None,
                        target_count=1 if box else 0, target_box=box)


def check(head_passed, base_passed=False, viewport="mobile", box=BUTTON):
    return CheckResult(change_id="EC1", description="Buy now is blue", target="testid=buy-button",
                       viewport_name=viewport, head=outcome(head_passed, box, "" if head_passed else "wrong color"),
                       base=outcome(base_passed, box))


def finding(layer, kind, box, keys=(), severity="warning"):
    return Finding(layer=layer, kind=kind, severity=severity, viewport_name="mobile", box=box, keys=keys)


def viewport(structure=(), geometry=(), unexplained=()):
    page = RenderResult(viewport_name="mobile", viewport_width=390, viewport_height=844, screenshot_path="",
                        aria_snapshot="", elements=[element("testid=x")], issues=[], page_width=390, page_height=844)
    return ViewportDiff(viewport_name="mobile", base=page, head=page, structure_findings=list(structure),
                        geometry_findings=list(geometry), pixel_findings=list(unexplained),
                        unexplained_pixel_findings=list(unexplained), aria_diff=[], diff_image_path="",
                        changed_pixel_ratio=0.0, seconds=0.0)


def labels(verdicts):
    return sorted((v.label, v.summary.split(":")[0]) for v in verdicts)


def test_change_on_a_satisfied_target_is_intended_and_elsewhere_is_a_regression():
    verdicts = classify_viewport(viewport(structure=[
        finding("structure", "style_changed", BUTTON, ("testid=buy-button",)),
        finding("structure", "style_changed", FOOTER, ("testid=footer",)),
    ]), [check(head_passed=True)])
    assert labels(verdicts) == [("intended", "style_changed testid=buy-button"),
                                ("regression", "unrequested style_changed testid=footer")]


def test_geometry_problem_on_the_intended_element_is_still_a_regression():
    verdicts = classify_viewport(viewport(geometry=[
        finding("geometry", "a11y_violation", BUTTON, ("testid=buy-button", "axe:button-name"), "error"),
    ]), [check(head_passed=True)])
    assert [v.label for v in verdicts] == ["regression"]


def test_failed_check_is_incomplete_and_its_target_does_not_excuse_changes():
    verdicts = classify_viewport(viewport(structure=[
        finding("structure", "style_changed", BUTTON, ("testid=buy-button",)),
    ]), [check(head_passed=False)])
    assert sorted(v.label for v in verdicts) == ["incomplete", "regression"]
    [incomplete] = [v for v in verdicts if v.label == "incomplete"]
    assert "wrong color" in incomplete.summary


def test_check_already_true_on_base_is_reported_as_not_discriminating():
    verdicts = classify_viewport(viewport(), [check(head_passed=True, base_passed=True)])
    assert [v.label for v in verdicts] == ["not_discriminating"]


def test_info_findings_get_no_verdict_and_other_viewports_checks_are_ignored():
    verdicts = classify_viewport(viewport(structure=[
        finding("structure", "moved", FOOTER, ("testid=footer",), "info"),
    ]), [check(head_passed=False, viewport="desktop")])
    assert verdicts == []


def test_intended_area_includes_where_the_target_was_on_base():
    # The button moved from (100,400) on base to (300,400) on head; a pixel change
    # at its OLD spot is part of the requested change, not a regression.
    moved_check = CheckResult(change_id="EC1", description="d", target="t", viewport_name="mobile",
                              head=outcome(True, Box(300, 400, 120, 46)), base=outcome(False, BUTTON))
    verdicts = classify_viewport(viewport(unexplained=[finding("pixel", "pixel_region", BUTTON)]), [moved_check])
    assert [v.label for v in verdicts] == ["intended"]

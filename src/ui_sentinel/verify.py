"""Replay a compiled Checklist on real pages with Playwright's own assertions.

Deterministic: no LLM. For every expected change and every viewport it
applies to, the check runs on HEAD (did the PR do it?) and on BASE (was it
already true before the PR?). A check that already passes on base cannot tell
whether the PR did anything, so it is flagged as "not discriminating".

The page is opened with render.open_stable_page, i.e. under the same noise
controls and sandbox as the screenshots and snapshots.
"""

from __future__ import annotations

from dataclasses import dataclass

from playwright.sync_api import Browser, Locator, Page, expect

from ui_sentinel.checklist import Checklist, ExpectedChange, Target
from ui_sentinel.models import Box
from ui_sentinel.render import RenderOptions, open_stable_page

# The pages are already settled (networkidle + Argos), so assertions should not
# wait long; a short timeout keeps a failing check fast instead of 5 s each.
ASSERTION_TIMEOUT_MS = 1000


@dataclass
class CheckOutcome:
    passed: bool
    message: str            # empty when passed; Playwright's first error line otherwise
    target_found: bool
    target_count: int
    target_box: Box | None  # document coordinates of the (first) target, if found and visible


@dataclass
class CheckResult:
    change_id: str
    description: str
    target: str
    viewport_name: str
    head: CheckOutcome
    base: CheckOutcome

    @property
    def satisfied(self) -> bool:
        return self.head.passed

    @property
    def discriminating(self) -> bool:
        """False when the check already passed before the PR: it cannot show the PR did anything."""
        return not self.base.passed


def locate(page: Page, target: Target) -> Locator:
    """Turn a Target into a Playwright locator (built-in locator engines only)."""
    if target.test_id is not None:
        return page.get_by_test_id(target.test_id)
    if target.role is not None:
        if target.name is not None:
            return page.get_by_role(target.role, name=target.name, exact=True)
        return page.get_by_role(target.role)
    return page.get_by_text(target.text, exact=True)


def _assert(locator: Locator, change: ExpectedChange) -> None:
    """Run the one Playwright assertion this check kind maps to. Raises AssertionError on failure."""
    check = change.check
    assertion = expect(locator)
    timeout = ASSERTION_TIMEOUT_MS
    if check.kind == "css":
        assertion.to_have_css(check.property, check.value, timeout=timeout)
    elif check.kind == "text":
        assertion.to_have_text(check.value, timeout=timeout)
    elif check.kind == "contains_text":
        assertion.to_contain_text(check.value, timeout=timeout)
    elif check.kind == "visible":
        assertion.to_be_visible(timeout=timeout)
    elif check.kind == "hidden":
        assertion.to_be_hidden(timeout=timeout)
    elif check.kind == "attribute":
        assertion.to_have_attribute(check.property, check.value, timeout=timeout)
    elif check.kind == "accessible_name":
        assertion.to_have_accessible_name(check.value, timeout=timeout)
    else:  # unreachable: the schema only allows the kinds above
        raise ValueError(f"unknown check kind {check.kind!r}")


def run_check(page: Page, change: ExpectedChange) -> CheckOutcome:
    """Evaluate one expected change on an open page."""
    locator = locate(page, change.target)
    count = locator.count()

    # Step 1: "hidden" is the one kind that passes when nothing matches (the element is gone).
    if count == 0 and change.check.kind != "hidden":
        return CheckOutcome(passed=False, message=f"target {change.target.describe()} not found",
                            target_found=False, target_count=0, target_box=None)

    # Step 2: several matches -> check the first, but say so (the target was ambiguous).
    target = locator.first if count > 1 else locator
    try:
        _assert(target, change)
        passed, message = True, ""
    except AssertionError as error:
        # Keep Playwright's first line (what was expected) plus its "Actual value"
        # line if present, so the reviewer sees what the page really has.
        lines = [line.strip() for line in str(error).strip().splitlines() if line.strip()]
        actual = next((line for line in lines if line.lower().startswith(("actual value", "received"))), None)
        passed, message = False, lines[0] + (f"; {actual}" if actual else "")
    if count > 1:
        message = (message + " " if message else "") + f"(target matched {count} elements; checked the first)"

    # Step 3: where the target is, in document coordinates (for classify.py).
    box = None
    if count > 0:
        raw = target.bounding_box()
        if raw is not None:
            scroll = page.evaluate("() => [window.scrollX, window.scrollY]")
            box = Box(raw["x"] + scroll[0], raw["y"] + scroll[1], raw["width"], raw["height"])
    return CheckOutcome(passed=passed, message=message, target_found=count > 0, target_count=count, target_box=box)


def verify_checklist(
    browser: Browser,
    base_location: str,
    head_location: str,
    checklist: Checklist,
    viewport_names: tuple[str, ...],
    options: RenderOptions = RenderOptions(),
) -> list[CheckResult]:
    results: list[CheckResult] = []
    for viewport_name in viewport_names:
        changes = [c for c in checklist.expected_changes if viewport_name in c.viewports]
        if not changes:
            continue
        # One page load per (side, viewport); every check for that viewport runs on it.
        outcomes: dict[str, dict[str, CheckOutcome]] = {}
        for side, location in (("head", head_location), ("base", base_location)):
            with open_stable_page(browser, location, viewport_name, options) as page:
                outcomes[side] = {change.id: run_check(page, change) for change in changes}
        for change in changes:
            results.append(CheckResult(
                change_id=change.id, description=change.description, target=change.target.describe(),
                viewport_name=viewport_name, head=outcomes["head"][change.id], base=outcomes["base"][change.id],
            ))
    return results

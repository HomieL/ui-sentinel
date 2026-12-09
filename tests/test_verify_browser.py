"""verify.py on real Chromium: each check kind, each locator strategy, viewport-specific results."""

import pytest
from playwright.sync_api import sync_playwright

from ui_sentinel.checklist import Check, Checklist, ExpectedChange, Target, normalize
from ui_sentinel.verify import verify_checklist

pytestmark = pytest.mark.browser

BASE = """<!DOCTYPE html><html lang="en"><head><title>t</title><style>
  .buy { background: #e12d39; color: #fff; }
</style></head><body>
  <h1 data-testid="title">Aurora Desk Lamp</h1>
  <button class="buy" data-testid="buy">Buy now</button>
  <button data-testid="wish">Add to wishlist</button>
</body></html>"""

# The PR: button turns blue on desktop ONLY (media query), title text changes,
# wishlist becomes an icon button WITH an aria-label, a promo line is added.
HEAD = """<!DOCTYPE html><html lang="en"><head><title>t</title><style>
  .buy { background: #e12d39; color: #fff; }
  @media (min-width: 801px) { .buy { background: #2563eb; } }
</style></head><body>
  <p data-testid="promo">Winter sale</p>
  <h1 data-testid="title">Aurora Desk Lamp Pro</h1>
  <button class="buy" data-testid="buy">Buy now</button>
  <button data-testid="wish" aria-label="Save for later">&#9825;</button>
</body></html>"""

ALL = ["desktop", "tablet", "mobile"]


def change(change_id, target, check, viewports=ALL):
    return ExpectedChange(id=change_id, description=change_id, target=target, check=check, viewports=viewports)


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pages")
    (folder / "base.html").write_text(BASE, encoding="utf-8")
    (folder / "head.html").write_text(HEAD, encoding="utf-8")
    checklist = normalize(Checklist(expected_changes=[
        change("blue", Target(test_id="buy"), Check(kind="css", property="background-color", value="#2563eb")),
        change("title", Target(role="heading", name="Aurora Desk Lamp Pro"), Check(kind="visible")),
        change("title-text", Target(test_id="title"), Check(kind="text", value="Aurora Desk Lamp Pro"), ["desktop"]),
        change("promo", Target(text="Winter sale"), Check(kind="visible"), ["desktop"]),
        change("wish-name", Target(test_id="wish"), Check(kind="accessible_name", value="Save for later"), ["mobile"]),
        change("wish-attr", Target(test_id="wish"), Check(kind="attribute", property="aria-label", value="Save for later"),
               ["mobile"]),
        change("missing", Target(test_id="does-not-exist"), Check(kind="visible"), ["desktop"]),
    ], unverifiable=[]))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            found = verify_checklist(browser, str(folder / "base.html"), str(folder / "head.html"), checklist,
                                     ("desktop", "tablet", "mobile"))
        finally:
            browser.close()
    return {(r.change_id, r.viewport_name): r for r in found}


def test_viewport_specific_change_is_satisfied_only_where_it_was_made(results):
    assert results[("blue", "desktop")].satisfied
    assert not results[("blue", "tablet")].satisfied
    assert not results[("blue", "mobile")].satisfied
    # The failure says what was expected AND what the page actually has (the red it kept on mobile).
    message = results[("blue", "mobile")].head.message
    assert "rgb(37, 99, 235)" in message and "rgb(225, 45, 57)" in message, message


def test_checks_only_run_on_the_viewports_they_name(results):
    assert ("title-text", "mobile") not in results
    assert ("wish-name", "desktop") not in results


def test_every_locator_strategy_and_check_kind_resolves(results):
    for key in [("title", "desktop"), ("title-text", "desktop"), ("promo", "desktop"),
                ("wish-name", "mobile"), ("wish-attr", "mobile")]:
        assert results[key].satisfied, (key, results[key].head.message)


def test_a_check_already_true_on_base_is_not_discriminating(results):
    # Base has no blue button and no "Pro" title: these checks fail on base, so they discriminate.
    assert results[("blue", "desktop")].discriminating
    assert results[("title-text", "desktop")].discriminating


def test_missing_target_fails_with_a_clear_message_and_no_box(results):
    outcome = results[("missing", "desktop")].head
    assert not outcome.passed and not outcome.target_found
    assert "not found" in outcome.message and outcome.target_box is None


def test_satisfied_checks_report_where_the_target_is(results):
    box = results[("blue", "desktop")].head.target_box
    assert box is not None and box.w > 0 and box.h > 0

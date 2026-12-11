"""finding_is_on: the one rule for "is this finding on that element?" (evaluation + classify)."""

from ui_sentinel.matching import finding_is_on, is_same_or_inside
from ui_sentinel.models import Box, Finding

NAV = "#offcanvas>div:nth-of-type(2)>ul:nth-of-type(1)"


def finding(keys=(), related=(), box=Box(800, 0, 40, 40)):
    return Finding(layer="geometry", kind="horizontal_overflow", severity="error", viewport_name="tablet",
                   box=box, keys=tuple(keys), related_keys=tuple(related))


def test_descendant_keys_are_inside_their_ancestor_and_lookalike_prefixes_are_not():
    assert is_same_or_inside(NAV, NAV)
    assert is_same_or_inside(NAV + ">li:nth-of-type(11)>a:nth-of-type(1)", NAV)
    assert not is_same_or_inside("#offcanvas2>div:nth-of-type(1)", "#offcanvas")   # prefix, not a child
    assert not is_same_or_inside("#offcanvas", NAV)                                  # ancestor, not inside


def test_overflow_is_on_the_container_whose_children_stick_out():
    # The offenders' box (x 800-840) lies outside the nav's box (x 0-768): only the keys can connect them.
    overflow = finding(keys=["page"], related=[NAV + ">li:nth-of-type(11)>a:nth-of-type(1)"])
    assert finding_is_on(overflow, NAV, Box(0, 0, 768, 56))
    assert not finding_is_on(finding(keys=["page"]), NAV, Box(0, 0, 768, 56))


def test_a_finding_on_an_unrelated_element_is_not_on_it():
    assert not finding_is_on(finding(keys=["#footer>p:nth-of-type(1)"]), NAV, Box(0, 0, 768, 56))

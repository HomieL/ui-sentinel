from helpers import DEFAULT_STYLES, element

from ui_sentinel.diff_structure import diff_elements, diff_issues
from ui_sentinel.models import Box, PageIssue


def kinds(findings):
    return sorted((f.kind, f.keys[0], f.severity) for f in findings)


def test_identical_snapshots_produce_no_findings():
    snapshot = [element("testid=a", text="hello"), element("testid=b", box=(0, 30, 100, 20))]
    assert diff_elements(snapshot, snapshot, "desktop") == []


def test_added_and_removed_visible_elements_are_reported():
    base = [element("testid=old")]
    head = [element("testid=new")]
    assert kinds(diff_elements(base, head, "desktop")) == [
        ("element_added", "testid=new", "warning"),
        ("element_removed", "testid=old", "warning"),
    ]


def test_element_that_becomes_hidden_is_reported_as_visibility_change():
    base = [element("testid=cta", visible=True, text="Buy now")]
    head = [element("testid=cta", visible=False, text="Buy now")]
    [finding] = diff_elements(base, head, "mobile")
    assert (finding.kind, finding.severity) == ("visibility_changed", "warning")
    # Where it WAS is the useful location: it is no longer visible in head.
    assert finding.box == base[0].box


def test_invisible_elements_are_ignored():
    base = [element("testid=hidden", visible=False, text="a")]
    head = [element("testid=hidden", visible=False, text="b")]
    assert diff_elements(base, head, "desktop") == []


def test_text_change_wins_over_move_in_kind_precedence():
    base = [element("testid=a", text="Add to wishlist")]
    head = [element("testid=a", box=(0, 50, 100, 20), text="Save for later")]
    [finding] = diff_elements(base, head, "desktop")
    assert finding.kind == "text_changed"
    assert finding.severity == "warning"
    assert "position" in finding.detail  # the move is still listed as detail


def test_pure_move_is_info():
    base = [element("testid=footer", box=(0, 700, 400, 50))]
    head = [element("testid=footer", box=(0, 760, 400, 50))]
    [finding] = diff_elements(base, head, "desktop")
    assert (finding.kind, finding.severity) == ("moved", "info")
    assert finding.base_box == Box(0, 700, 400, 50)


def test_move_within_tolerance_is_not_reported():
    base = [element("testid=a", box=(0, 0, 100, 20))]
    head = [element("testid=a", box=(1.5, 0.5, 100, 20))]
    assert diff_elements(base, head, "desktop") == []


def test_attribute_removal_is_reported():
    base = [element("testid=btn", attributes={"aria-label": "Add to wishlist"})]
    head = [element("testid=btn", attributes={})]
    [finding] = diff_elements(base, head, "desktop")
    assert finding.kind == "attribute_changed"
    assert "@aria-label" in finding.detail


def test_inherited_style_echo_on_child_is_dropped():
    # Changing a button's color also changes its inner span's computed color.
    blue = {**DEFAULT_STYLES, "color": "rgb(0, 0, 255)"}
    base = [element("testid=button", box=(0, 0, 100, 40)), element("testid=button>span", box=(10, 10, 50, 20))]
    head = [element("testid=button", box=(0, 0, 100, 40), styles=blue),
            element("testid=button>span", box=(10, 10, 50, 20), styles=blue)]
    assert kinds(diff_elements(base, head, "desktop")) == [("style_changed", "testid=button", "warning")]


def test_child_with_its_own_extra_style_change_is_kept():
    parent_blue = {**DEFAULT_STYLES, "color": "rgb(0, 0, 255)"}
    child_blue_and_big = {**parent_blue, "font-size": "20px"}
    base = [element("testid=button", box=(0, 0, 100, 40)), element("testid=button>span", box=(10, 10, 50, 20))]
    head = [element("testid=button", box=(0, 0, 100, 40), styles=parent_blue),
            element("testid=button>span", box=(10, 10, 50, 20), styles=child_blue_and_big)]
    assert len(diff_elements(base, head, "desktop")) == 2


def test_container_resized_by_added_child_is_info_but_leaf_resize_is_warning():
    base = [element("testid=nav", box=(0, 0, 200, 30)), element("testid=price", box=(0, 100, 120, 30))]
    head = [element("testid=nav", box=(0, 0, 300, 30)), element("testid=nav-deals", box=(210, 5, 80, 20)),
            element("testid=price", box=(0, 100, 60, 30))]
    assert kinds(diff_elements(base, head, "desktop")) == [
        ("element_added", "testid=nav-deals", "warning"),
        ("resized", "testid=nav", "info"),
        ("resized", "testid=price", "warning"),
    ]


def test_only_issues_new_in_head_are_reported():
    pre_existing = PageIssue("elements_overlap", ("testid=a", "testid=b"), Box(0, 0, 5, 5))
    new_issue = PageIssue("text_truncated", ("testid=price",), Box(0, 0, 50, 30))
    findings = diff_issues([pre_existing], [pre_existing, new_issue, new_issue], "mobile")
    assert [(f.kind, f.keys, f.severity, f.layer) for f in findings] == [
        ("text_truncated", ("testid=price",), "error", "geometry"),
    ]


# ---- added after mutation testing: boundaries and set operations nothing pinned down ----

def test_a_move_of_exactly_the_tolerance_is_ignored_and_just_over_it_is_reported():
    base = [element("testid=a", box=(0, 0, 100, 20))]
    assert diff_elements(base, [element("testid=a", box=(2, 2, 100, 20))], "d") == []          # == 2px: same place
    [moved] = diff_elements(base, [element("testid=a", box=(2.5, 0, 100, 20))], "d")          # > 2px: moved
    assert moved.kind == "moved"
    assert diff_elements(base, [element("testid=a", box=(0, 0, 102, 22))], "d") == []          # == 2px: same size
    [resized] = diff_elements(base, [element("testid=a", box=(0, 0, 100, 22.5))], "d")
    assert resized.kind == "resized"


def test_an_attribute_or_style_present_only_in_head_is_reported():
    base = [element("testid=btn", attributes={})]
    [added] = diff_elements(base, [element("testid=btn", attributes={"aria-label": "Save"})], "d")
    assert added.kind == "attribute_changed" and "@aria-label: None -> 'Save'" in added.detail
    base_styles = {"color": "rgb(0, 0, 0)"}
    head_styles = {"color": "rgb(0, 0, 0)", "outline-color": "rgb(255, 0, 0)"}
    [styled] = diff_elements([element("testid=x", styles=base_styles)], [element("testid=x", styles=head_styles)], "d")
    assert styled.kind == "style_changed" and "outline-color: None -> rgb(255, 0, 0)" in styled.detail


def test_every_style_change_is_listed_in_the_detail():
    base = [element("testid=x", styles={"color": "a", "font-size": "1px"})]
    head = [element("testid=x", styles={"color": "b", "font-size": "2px"})]
    [finding] = diff_elements(base, head, "d")
    assert finding.detail == "color: a -> b; font-size: 1px -> 2px"


def test_child_whose_style_change_is_a_strict_subset_of_its_parents_is_an_echo():
    # Parent changed color AND font-size; child inherits only the color change.
    parent_base = {"color": "rgb(0, 0, 0)", "font-size": "16px"}
    parent_head = {"color": "rgb(0, 0, 255)", "font-size": "18px"}
    child_head = {"color": "rgb(0, 0, 255)", "font-size": "16px"}
    base = [element("testid=p", box=(0, 0, 100, 40), styles=parent_base),
            element("testid=p>span", box=(10, 10, 50, 20), styles=parent_base)]
    head = [element("testid=p", box=(0, 0, 100, 40), styles=parent_head),
            element("testid=p>span", box=(10, 10, 50, 20), styles=child_head)]
    assert kinds(diff_elements(base, head, "d")) == [("style_changed", "testid=p", "warning")]


def test_child_exactly_on_the_parents_edge_is_still_inside_it():
    # expanded(1) tolerance: a child whose box equals the parent's box +/- 1px is "inside".
    blue = {**DEFAULT_STYLES, "color": "rgb(0, 0, 255)"}
    base = [element("testid=p", box=(10, 10, 100, 40)), element("testid=p>span", box=(9.5, 9.5, 101, 41))]
    head = [element("testid=p", box=(10, 10, 100, 40), styles=blue),
            element("testid=p>span", box=(9.5, 9.5, 101, 41), styles=blue)]
    assert len(diff_elements(base, head, "d")) == 1


def test_an_invisible_element_does_not_stop_later_elements_from_being_compared():
    base = [element("testid=hidden", visible=False, text="a"), element("testid=shown", text="old")]
    head = [element("testid=hidden", visible=False, text="b"), element("testid=shown", text="new")]
    assert kinds(diff_elements(base, head, "d")) == [("text_changed", "testid=shown", "warning")]


def test_text_change_and_visibility_change_are_each_detected_alone():
    [text] = diff_elements([element("testid=t", text="a")], [element("testid=t", text="b")], "d")
    assert text.kind == "text_changed"
    [shown] = diff_elements([element("testid=t", visible=False)], [element("testid=t", visible=True)], "d")
    assert shown.kind == "visibility_changed"


def test_a_resized_leaf_next_to_a_container_keeps_its_own_severity():
    # Two resized elements, neither containing the other: both stay warnings.
    base = [element("testid=a", box=(0, 0, 50, 20)), element("testid=b", box=(100, 0, 50, 20))]
    head = [element("testid=a", box=(0, 0, 60, 20)), element("testid=b", box=(100, 0, 40, 20))]
    assert [f.severity for f in diff_elements(base, head, "d")] == ["warning", "warning"]


def test_parent_and_child_with_the_same_box_and_change_keep_exactly_one_finding():
    # Regression test: <a><span>Buy now</span></a>, same box, link color changed.
    # They used to cancel each other out and the change disappeared.
    blue = {**DEFAULT_STYLES, "color": "rgb(0, 0, 255)"}
    base = [element("testid=link", box=(0, 0, 80, 20)), element("testid=link>span", box=(0, 0, 80, 20))]
    head = [element("testid=link", box=(0, 0, 80, 20), styles=blue),
            element("testid=link>span", box=(0, 0, 80, 20), styles=blue)]
    assert kinds(diff_elements(base, head, "d")) == [("style_changed", "testid=link", "warning")]


# ---- step 4b: neighbors stretched or squeezed by a sibling (found on the Bootstrap pricing page) ----

def pricing_row(free_card_height, pro_card_height, free_text="Sign up"):
    """A flex row of two equal-height cards; the Free card's button text decides its height."""
    return [
        element("row", box=(0, 0, 400, max(free_card_height, pro_card_height))),  # the row grows with its cards
        element("row>free", box=(0, 0, 200, free_card_height), parent="row"),
        element("row>free>button", box=(10, 250, 180, free_card_height - 260), text=free_text, parent="row>free"),
        element("row>pro", box=(200, 0, 200, pro_card_height), parent="row"),
    ]


def test_a_card_stretched_to_match_its_changed_sibling_is_info():
    base = pricing_row(300, 300)
    head = pricing_row(330, 330, free_text="Start your free 30-day trial")
    findings = {f.keys[0]: f for f in diff_elements(base, head, "desktop")}
    assert findings["row>free>button"].severity == "warning"      # the real change
    assert findings["row>free"].severity == "info"                # container of it (step 4)
    assert findings["row>pro"].severity == "info"                 # stretched sibling (step 4b)
    assert "sibling" in findings["row>pro"].detail


def test_two_stretched_siblings_cannot_justify_each_other():
    # Both resized, nothing else changed: there is no real change in their parent, so both stay warnings.
    base = [element("row", box=(0, 0, 400, 300)),
            element("row>a", box=(0, 0, 200, 300), parent="row"), element("row>b", box=(200, 0, 200, 300), parent="row")]
    head = [element("row", box=(0, 0, 400, 300)),
            element("row>a", box=(0, 0, 200, 340), parent="row"), element("row>b", box=(200, 0, 200, 340), parent="row")]
    assert {f.keys[0]: f.severity for f in diff_elements(base, head, "d")} == {"row>a": "warning", "row>b": "warning"}


def test_a_change_outside_the_parent_does_not_excuse_a_resize():
    base = [element("row", box=(0, 0, 400, 100)), element("row>a", box=(0, 0, 200, 100), parent="row"),
            element("footer", box=(0, 500, 400, 20), text="(c) 2025")]
    head = [element("row", box=(0, 0, 400, 100)), element("row>a", box=(0, 0, 120, 100), parent="row"),
            element("footer", box=(0, 500, 400, 20), text="(c) 2026")]
    assert {f.keys[0]: f.severity for f in diff_elements(base, head, "d")} == {"row>a": "warning", "footer": "warning"}


def test_an_element_without_a_known_parent_keeps_its_severity():
    base = [element("a", box=(0, 0, 200, 100)), element("b", box=(0, 200, 50, 20), text="x")]
    head = [element("a", box=(0, 0, 120, 100)), element("b", box=(0, 200, 50, 20), text="y")]
    assert {f.keys[0]: f.severity for f in diff_elements(base, head, "d")}["a"] == "warning"


def test_accepted_cost_a_squeezed_leaf_is_info_too():
    # Documented trade-off (docs/adr/0002): an image squeezed by a sibling's growth, with no
    # truncation/overflow/overlap, is reported as info. Pinned so the cost stays visible.
    base = [element("row", box=(0, 0, 400, 100)), element("row>img", box=(0, 0, 200, 100), tag="img", parent="row"),
            element("row>text", box=(200, 0, 200, 100), text="short", parent="row")]
    head = [element("row", box=(0, 0, 400, 100)), element("row>img", box=(0, 0, 60, 100), tag="img", parent="row"),
            element("row>text", box=(60, 0, 340, 100), text="a much longer description", parent="row")]
    assert {f.keys[0]: f.severity for f in diff_elements(base, head, "d")}["row>img"] == "info"

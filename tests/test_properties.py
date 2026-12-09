"""Property-based tests (Hypothesis): rules that must hold for ANY input.

Example-based tests check answers I worked out by hand, so they share my
blind spots. These check properties that need no hand-computed answer, on
thousands of generated inputs; Hypothesis shrinks any failure to a minimal case.
"""

import numpy as np
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays

from ui_sentinel.diff_pixels import changed_pixel_mask, group_into_regions
from ui_sentinel.diff_structure import diff_elements, diff_issues
from ui_sentinel.models import Box, ElementSnapshot, PageIssue
from ui_sentinel.pipeline import explained_share

# ---------- strategies ----------

coords = st.integers(min_value=0, max_value=500)
sizes = st.integers(min_value=0, max_value=300)
boxes = st.builds(Box, coords, coords, sizes, sizes)
styles = st.fixed_dictionaries({
    "color": st.sampled_from(["rgb(0, 0, 0)", "rgb(0, 0, 255)"]),
    "font-size": st.sampled_from(["14px", "16px"]),
})


@st.composite
def snapshots(draw):
    """A list of elements with unique keys, like one render's element list."""
    count = draw(st.integers(min_value=0, max_value=12))
    return [
        ElementSnapshot(key=f"testid=e{i}", tag="div", own_text=draw(st.sampled_from(["", "a", "b"])),
                        box=draw(boxes), visible=draw(st.booleans()), styles=draw(styles),
                        attributes=draw(st.sampled_from([{}, {"aria-label": "x"}])), is_truncated=False)
        for i in range(count)
    ]


issue_strategy = st.builds(
    PageIssue,
    kind=st.sampled_from(["text_truncated", "elements_overlap", "a11y_violation"]),
    keys=st.tuples(st.sampled_from(["testid=a", "testid=b", "testid=c"])),
    box=boxes,
)


def shifted(snapshot, dx, dy):
    return [ElementSnapshot(e.key, e.tag, e.own_text, Box(e.box.x + dx, e.box.y + dy, e.box.w, e.box.h),
                            e.visible, e.styles, e.attributes, e.is_truncated) for e in snapshot]


# ---------- Box ----------

@given(boxes, boxes)
def test_intersection_is_symmetric_and_bounded(a, b):
    area = a.intersection_area(b)
    assert area == b.intersection_area(a)
    assert 0 <= area <= min(a.area, b.area)


@given(boxes, boxes)
def test_containment_means_full_intersection(a, b):
    if a.contains(b):
        assert a.intersection_area(b) == b.area


# ---------- structure layer ----------

@given(snapshots())
def test_a_page_compared_with_itself_has_no_findings(snapshot):
    assert diff_elements(snapshot, snapshot, "desktop") == []


@given(snapshots(), snapshots(), st.integers(-200, 200), st.integers(-200, 200))
def test_moving_the_whole_page_does_not_change_what_differs(base, head, dx, dy):
    # Same edit seen at a different scroll offset: the kinds of change must be identical.
    original = sorted((f.kind, f.keys, f.severity) for f in diff_elements(base, head, "desktop"))
    moved = sorted((f.kind, f.keys, f.severity) for f in
                   diff_elements(shifted(base, dx, dy), shifted(head, dx, dy), "desktop"))
    assert original == moved


@given(snapshots(), snapshots())
def test_every_finding_names_an_element_from_one_of_the_two_pages(base, head):
    known = {e.key for e in base} | {e.key for e in head}
    for finding in diff_elements(base, head, "desktop"):
        assert set(finding.keys) <= known


# ---------- geometry layer ----------

@given(st.lists(issue_strategy, max_size=8), st.lists(issue_strategy, max_size=8))
def test_only_issues_absent_from_base_are_reported_once(base, head):
    reported = diff_issues(base, head, "mobile")
    base_identities = {i.identity for i in base}
    identities = [(f.kind, f.keys) for f in reported]
    assert not set(identities) & base_identities        # nothing pre-existing is blamed on the PR
    assert len(identities) == len(set(identities))      # each new issue reported once
    assert set(identities) == {i.identity for i in head} - base_identities  # and none is lost


# ---------- pixel layer ----------

small_images = arrays(np.int16, st.tuples(st.integers(4, 24), st.integers(4, 24), st.just(3)),
                      elements=st.integers(0, 255))


@settings(max_examples=60, deadline=None)
@given(small_images)
def test_an_image_compared_with_itself_has_no_changed_pixels(image):
    assert not changed_pixel_mask(image, image).any()


@given(arrays(np.bool_, st.tuples(st.integers(1, 40), st.integers(1, 40))))
def test_regions_cover_every_changed_pixel_that_is_not_dropped_as_a_speck(mask):
    regions = group_into_regions(mask, merge_distance_px=2, min_changed_pixels=1)
    ys, xs = np.nonzero(mask)
    for x, y in zip(xs, ys):
        assert any(r.x <= x < r.x + r.w and r.y <= y < r.y + r.h for r in regions)


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 30), st.integers(-15, 15), st.integers(-15, 15))
def test_content_that_only_moved_is_fully_explained_by_its_shift(top, dx, dy):
    # A block drawn at (20, top) in base and (20 + dx, top + dy) in head.
    # Precondition: every changed pixel's shift source lies inside the image.
    # (When it does not, the pixel is deliberately left unexplained; see the
    # example test below. Hypothesis found this boundary case.)
    changed_top, changed_bottom = top + 10 + min(0, dy), top + 20 + max(0, dy)
    changed_left, changed_right = 20 + min(0, dx), 40 + max(0, dx)
    assume(changed_top - dy >= 0 and changed_bottom - dy <= 80)
    assume(changed_left - dx >= 0 and changed_right - dx <= 80)

    base = np.full((80, 80, 3), 255, dtype=np.int16)
    head = base.copy()
    base[top + 10: top + 20, 20:40] = 0
    head[top + 10 + dy: top + 20 + dy, 20 + dx: 40 + dx] = 0
    mask = np.abs(base - head).max(axis=2) > 0
    for region in group_into_regions(mask, merge_distance_px=1, min_changed_pixels=1):
        share = explained_share(region, mask, base, head, boxes=[], shifts=[(dx, dy)])
        assert share == 1.0


def test_pixel_whose_shift_source_is_outside_the_page_stays_unexplained():
    # Decision (conservative): if a pixel's content would have come from outside
    # the screenshot, we cannot know it moved, so it is NOT explained. Worst
    # case: one extra region reported; the alternative could hide a real change.
    base = np.full((40, 40, 3), 255, dtype=np.int16)
    head = base.copy()
    base[0:10, 10:20] = 0     # block at the very top...
    head[11:21, 10:20] = 0    # ...moved down by 11 px
    mask = np.abs(base - head).max(axis=2) > 0
    [region] = group_into_regions(mask, merge_distance_px=1, min_changed_pixels=1)
    share = explained_share(region, mask, base, head, boxes=[], shifts=[(0, 11)])
    # Rows 0-10 of the old position have their source above the page (rows -11..-1).
    assert 0 < share < 1.0

"""The layered pipeline's rule for which pixel regions the structure layer explains."""

import numpy as np

from ui_sentinel.diff_pixels import changed_pixel_mask, group_into_regions
from ui_sentinel.models import Box, Finding
from ui_sentinel.pipeline import explained_share, explaining_boxes, observed_shifts


def moved_finding(base_box, head_box, kind="moved", severity="info"):
    return Finding(layer="structure", kind=kind, severity=severity, viewport_name="desktop",
                   box=head_box, keys=("k",), base_box=base_box)


def page_with_block(top):
    image = np.full((200, 100, 3), 255, dtype=np.int16)
    image[top:top + 20, 10:90] = 0
    return image


def test_content_that_only_moved_is_explained_by_the_observed_shift():
    base = page_with_block(top=50)
    head = page_with_block(top=80)
    mask = changed_pixel_mask(base, head)
    [region] = group_into_regions(mask)
    finding = moved_finding(Box(10, 50, 80, 20), Box(10, 80, 80, 20))
    # Even with no boxes at all, the shift alone explains every changed pixel.
    share = explained_share(region, mask, base, head, boxes=[], shifts=observed_shifts([finding]))
    assert share == 1.0


def test_a_real_change_is_not_explained_by_an_unrelated_shift():
    base = page_with_block(top=50)
    head = base.copy()
    head[150:170, 10:90] = (255, 0, 0)  # new red bar, nothing moved there
    mask = changed_pixel_mask(base, head)
    [region] = group_into_regions(mask)
    share = explained_share(region, mask, base, head, boxes=[], shifts=[(0, 7)])
    assert share == 0.0


def test_explaining_boxes_skip_containers_but_keep_base_and_head_of_leaves():
    container = moved_finding(Box(0, 0, 100, 200), Box(0, 0, 100, 220), kind="resized")
    leaf = moved_finding(Box(10, 50, 80, 20), Box(10, 80, 80, 20))
    boxes = explaining_boxes([container, leaf])
    assert Box(0, 0, 100, 220) not in boxes
    assert boxes == [Box(10, 80, 80, 20), Box(10, 50, 80, 20)]


def test_observed_shifts_are_ordered_by_frequency():
    findings = [
        moved_finding(Box(0, 0, 10, 10), Box(0, 30, 10, 10)),
        moved_finding(Box(0, 50, 10, 10), Box(0, 80, 10, 10)),
        moved_finding(Box(0, 0, 10, 10), Box(5, 0, 10, 10)),
    ]
    assert observed_shifts(findings) == [(0, 30), (5, 0)]


# ---- added after mutation testing: rule (a), explanation by finding boxes, had no unit test ----

def mask_with_block(x0, y0, x1, y1, size=100):
    """A changed-pixel mask with one changed rectangle, plus identical base/head images (no shift can explain it)."""
    mask = np.zeros((size, size), dtype=bool)
    mask[y0:y1, x0:x1] = True
    base = np.full((size, size, 3), 255, dtype=np.int16)
    head = base.copy()
    head[mask] = 0
    return mask, base, head


def test_a_box_covering_the_whole_region_explains_all_of_it():
    mask, base, head = mask_with_block(20, 20, 40, 30)
    region = Box(20, 20, 20, 10)
    assert explained_share(region, mask, base, head, boxes=[Box(10, 10, 50, 50)], shifts=[]) == 1.0


def test_a_box_covering_half_the_changed_pixels_explains_exactly_half():
    mask, base, head = mask_with_block(20, 20, 40, 30)          # 20 x 10 = 200 changed pixels
    region = Box(20, 20, 20, 10)
    # Box covers columns 20..29 of the 20..39 range -> 100 of 200 pixels.
    assert explained_share(region, mask, base, head, boxes=[Box(20, 20, 10, 10)], shifts=[]) == 0.5


def test_a_box_beside_the_region_explains_nothing():
    mask, base, head = mask_with_block(20, 20, 40, 30)
    region = Box(20, 20, 20, 10)
    assert explained_share(region, mask, base, head, boxes=[Box(60, 60, 10, 10)], shifts=[]) == 0.0


def test_a_box_starting_inside_and_running_past_the_region_is_clipped_correctly():
    mask, base, head = mask_with_block(20, 20, 40, 30)
    region = Box(20, 20, 20, 10)
    # Box from x=30 to x=90, y=25 to y=95: covers columns 30..39 and rows 25..29 of the region = 10 x 5 = 50 pixels.
    assert explained_share(region, mask, base, head, boxes=[Box(30, 25, 60, 70)], shifts=[]) == 0.25


def test_a_pixel_differing_by_exactly_the_threshold_counts_as_the_same_moved_content():
    base = np.full((20, 20, 3), 255, dtype=np.int16)
    head = base.copy()
    base[5:10, 5:10] = 100
    head[6:11, 5:10] = 100 + 24            # moved down 1px AND exactly PIXEL_CHANNEL_THRESHOLD lighter
    mask = np.abs(base - head).max(axis=2) > 0
    [region] = group_into_regions(mask, merge_distance_px=1, min_changed_pixels=1)
    share = explained_share(region, mask, base, head, boxes=[], shifts=[(0, 1)])
    assert share == 1.0                     # <= threshold is "same"; a "<" would leave the moved block unexplained


def test_explaining_boxes_ignore_zero_area_findings():
    zero = moved_finding(Box(10, 10, 0, 0), Box(10, 10, 0, 0))
    leaf = moved_finding(Box(50, 50, 5, 5), Box(60, 60, 5, 5))
    assert explaining_boxes([zero, leaf]) == [Box(60, 60, 5, 5), Box(50, 50, 5, 5)]


def test_findings_for_each_method_returns_exactly_its_layers():
    from ui_sentinel.pipeline import ViewportDiff

    def f(layer, name):
        return Finding(layer=layer, kind=name, severity="warning", viewport_name="d", box=Box(0, 0, 1, 1))

    structure, geometry = f("structure", "s"), f("geometry", "g")
    pixel, unexplained = f("pixel", "p"), f("pixel", "u")
    viewport = ViewportDiff(viewport_name="d", base=None, head=None, structure_findings=[structure],
                            geometry_findings=[geometry], pixel_findings=[pixel, unexplained],
                            unexplained_pixel_findings=[unexplained], aria_diff=[], diff_image_path="",
                            changed_pixel_ratio=0.0, seconds=0.0)
    assert viewport.findings_for("pixel_only") == [pixel, unexplained]
    assert viewport.findings_for("structural") == [structure, geometry]
    assert viewport.findings_for("layered") == [structure, geometry, unexplained]
    import pytest
    with pytest.raises(ValueError):
        viewport.findings_for("nonsense")


# ---- fractional shifts (rule b) and the page-size strip (rule c): found on real pages ----

def page_with_block_at(top: float):
    """A black block whose top edge sits at a fractional row: the edge row is a gray blend (anti-aliasing)."""
    whole = int(np.floor(top))
    fraction = top - whole
    image = np.full((200, 100, 3), 255, dtype=np.int16)
    image[whole + 1:whole + 21, 10:90] = 0
    image[whole, 10:90] = round(255 * fraction)           # partly covered row
    image[whole + 21, 10:90] = round(255 * (1 - fraction))  # bottom edge, partly covered
    return image


def test_content_moved_by_a_fractional_shift_is_explained():
    base = page_with_block_at(50.0)
    head = page_with_block_at(52.6)
    # Every differing pixel, not pixelmatch's mask: pixelmatch already drops some blended
    # edge pixels as anti-aliasing, and this test is about the explanation rule alone.
    mask = (base != head).any(axis=2)
    regions = group_into_regions(mask)          # top edge and bottom edge
    assert len(regions) == 2
    finding = moved_finding(Box(10, 50, 80, 20), Box(10, 52.6, 80, 20))
    assert observed_shifts([finding]) == [(0, 2.6)]
    for region in regions:
        assert explained_share(region, mask, base, head, boxes=[], shifts=[(0, 2.6)]) == 1.0
    # Why it matters: rounding to a whole-pixel shift leaves the blended edge rows unexplained.
    assert any(explained_share(region, mask, base, head, boxes=[], shifts=[(0, 3)]) < 1.0 for region in regions)


def test_a_fractional_shift_does_not_explain_a_real_change_in_a_flat_area():
    base = page_with_block_at(50.0)
    head = page_with_block_at(52.6)
    head[150:170, 10:90] = (255, 0, 0)    # new red bar where base and both shifted candidates are white
    mask = changed_pixel_mask(base, head)
    bar = next(region for region in group_into_regions(mask) if region.y >= 140)
    assert explained_share(bar, mask, base, head, boxes=[], shifts=[(0, 2.6)]) == 0.0


def test_shifts_bracketing_the_same_whole_pixels_count_once():
    findings = [moved_finding(Box(0, 0, 10, 10), Box(0, 2.4, 10, 10)),
                moved_finding(Box(0, 50, 10, 10), Box(0, 52.7, 10, 10)),
                moved_finding(Box(0, 0, 10, 10), Box(0, 3, 10, 10))]
    assert observed_shifts(findings) == [(0, 2.4), (0, 3)]


def test_the_strip_only_one_version_covers_is_explained_by_the_page_size_change():
    # Head page is 40 px shorter: head is padded below 160, so the strip "differs" from base's footer.
    base = np.full((200, 100, 3), 255, dtype=np.int16)
    base[180:195, 10:90] = 0                      # base footer
    head = base.copy()
    head[160:, :] = (255, 0, 255)                 # padding (head page ends at 160)
    mask = changed_pixel_mask(base, head)
    [region] = group_into_regions(mask)
    assert explained_share(region, mask, base, head, boxes=[], shifts=[]) == 0.0
    assert explained_share(region, mask, base, head, boxes=[], shifts=[], common_size=(160, 100)) == 1.0


def test_the_page_size_rule_does_not_reach_inside_the_common_area():
    base = np.full((200, 100, 3), 255, dtype=np.int16)
    head = base.copy()
    head[100:120, 10:90] = 0                       # a real change, well inside both pages
    mask = changed_pixel_mask(base, head)
    [region] = group_into_regions(mask)
    assert explained_share(region, mask, base, head, boxes=[], shifts=[], common_size=(160, 100)) == 0.0

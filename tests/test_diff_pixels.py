import numpy as np
from PIL import Image

from ui_sentinel.diff_pixels import changed_pixel_mask, diff_screenshots, group_into_regions
from ui_sentinel.models import Box


def blank(height=100, width=100):
    return np.full((height, width, 3), 255, dtype=np.int16)


def test_identical_images_have_no_regions():
    image = blank()
    assert group_into_regions(changed_pixel_mask(image, image)) == []


def test_small_color_jitter_below_threshold_is_ignored():
    base = blank()
    head = blank()
    head[10:20, 10:20] = 240  # 15 levels darker: anti-aliasing-sized difference
    assert group_into_regions(changed_pixel_mask(base, head)) == []


def test_one_changed_block_gives_its_exact_bounding_box():
    base = blank()
    head = blank()
    head[10:20, 30:50] = 0
    assert group_into_regions(changed_pixel_mask(base, head)) == [Box(30, 10, 20, 10)]


def test_nearby_changes_merge_but_far_changes_stay_separate():
    base = blank(100, 200)
    head = blank(100, 200)
    head[10:15, 10:15] = 0
    head[10:15, 18:23] = 0     # 3px gap: merged with the first block
    head[80:85, 150:155] = 0   # far away: its own region
    regions = group_into_regions(changed_pixel_mask(base, head))
    assert regions == [Box(10, 10, 13, 5), Box(150, 80, 5, 5)]


def test_specks_are_dropped():
    base = blank()
    head = blank()
    head[50, 50] = 0  # one pixel
    assert group_into_regions(changed_pixel_mask(base, head)) == []


def test_taller_head_page_counts_extra_strip_as_changed(tmp_path):
    base_path = tmp_path / "base.png"
    head_path = tmp_path / "head.png"
    Image.new("RGB", (50, 40), "white").save(base_path)
    Image.new("RGB", (50, 60), "white").save(head_path)
    result = diff_screenshots(str(base_path), str(head_path), tmp_path / "diff.png")
    assert result.regions == [Box(0, 40, 50, 20)]
    assert (tmp_path / "diff.png").exists()


def test_diff_image_is_optional(tmp_path):
    path = tmp_path / "same.png"
    Image.new("RGB", (20, 20), "white").save(path)
    result = diff_screenshots(str(path), str(path), None)
    assert result.regions == [] and result.diff_image_path == ""

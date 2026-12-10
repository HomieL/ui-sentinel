"""Differential test: our pixel mask (C++ pybind11-pixelmatch) vs the pure-Python pixelmatch.

The pure-Python port is the oracle: it was the implementation behind every
Phase-1 number. The C++ port is ~50x faster but must give the SAME mask, pixel
for pixel, or the benchmark results would silently change. Before switching,
all 73 real screenshot pairs under runs/ were compared: 73/73 identical.
These tests keep it that way on generated images (and on a new library version).
"""

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays
from PIL import Image, ImageDraw
from pixelmatch.contrib.PIL import pixelmatch as python_pixelmatch

from ui_sentinel.diff_pixels import PIXELMATCH_THRESHOLD, changed_pixel_mask


def oracle_mask(base: np.ndarray, head: np.ndarray, threshold: float = PIXELMATCH_THRESHOLD) -> np.ndarray:
    """The pre-switch implementation, verbatim in behavior: pure-Python pixelmatch, diff_mask=True."""
    base_image = Image.fromarray(base.astype(np.uint8), "RGB").convert("RGBA")
    head_image = Image.fromarray(head.astype(np.uint8), "RGB").convert("RGBA")
    output = Image.new("RGBA", base_image.size, (0, 0, 0, 0))
    python_pixelmatch(base_image, head_image, output, threshold=threshold, diff_mask=True)
    return np.asarray(output)[:, :, 3] > 0


def text_image(text: str, x: int, color=(20, 20, 20), size=(120, 40)) -> np.ndarray:
    """Anti-aliased text: exercises pixelmatch's anti-aliasing detection, the subtle part."""
    image = Image.new("RGB", size, (255, 255, 255))
    ImageDraw.Draw(image).text((x, 10), text, fill=color)
    return np.asarray(image, dtype=np.int16)


@pytest.mark.parametrize("base_args, head_args", [
    (("Buy now", 5), ("Buy now", 5)),                        # identical: empty mask
    (("Buy now", 5), ("Buy now", 6)),                        # 1 px shift: mostly anti-aliasing
    (("Buy now", 5), ("Buy now", 5, (37, 99, 235))),         # color change
    (("$1,299.00", 5), ("$1,29", 5)),                        # truncated price
])
def test_same_mask_as_python_pixelmatch_on_text(base_args, head_args):
    base, head = text_image(*base_args), text_image(*head_args)
    np.testing.assert_array_equal(changed_pixel_mask(base, head), oracle_mask(base, head))


@settings(max_examples=40, deadline=None)
@given(
    base=arrays(np.int16, (12, 16, 3), elements=st.integers(0, 255)),
    edits=st.lists(st.tuples(st.integers(0, 11), st.integers(0, 15), st.integers(0, 255)), max_size=30),
    threshold=st.sampled_from([0.0, 0.05, PIXELMATCH_THRESHOLD, 0.5]),
)
def test_same_mask_as_python_pixelmatch_on_random_images(base, edits, threshold):
    head = base.copy()
    for y, x, value in edits:
        head[y, x] = value
    np.testing.assert_array_equal(changed_pixel_mask(base, head, threshold), oracle_mask(base, head, threshold))


def test_rejects_mismatched_shapes_loudly():
    # The C++ binding returns -1 (not an exception) on bad input; we must not turn that into "no change".
    with pytest.raises(ValueError):
        changed_pixel_mask(np.zeros((4, 4, 3), np.int16), np.zeros((4, 5, 3), np.int16))

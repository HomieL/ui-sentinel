"""Layer 2 (pixel): compare two screenshots and group changed pixels into regions.

This is also the "pixel-only baseline" the benchmark compares against: it is
roughly what a classic visual-regression tool reports.

Which pixels changed is decided by pixelmatch (mapbox/pixelmatch, the comparator
behind many visual-testing tools): a perceptual (YIQ) color distance plus
anti-aliasing detection, so font-smoothing differences are not reported.
Grouping changed pixels into regions uses OpenCV.

Implementation: the C++ port (pybind11-pixelmatch), not the pure-Python one.
Measured: same mask on all 73 real screenshot pairs, ~50x faster. The pure-Python
loop held the GIL for ~3.5 s per check, which made threads in one worker
process queue behind each other (see docs/adr/0004). The pure-Python port stays
as the test oracle (tests/test_pixelmatch_backend.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from pybind11_pixelmatch import Options as PixelmatchOptions
from pybind11_pixelmatch import pixelmatch

from ui_sentinel.models import Box

# pixelmatch's perceptual threshold (0-1). 0.1 is the upstream default; we do
# not tune it, so the pixel baseline is the "stock" tool, not one fitted to our samples.
PIXELMATCH_THRESHOLD = 0.1

# Used ONLY by the layered pipeline's moved-content check (pipeline.explained_share),
# which compares head pixels with shifted base pixels: a pixel counts as
# "the same" when no RGB channel differs by more than this (0-255).
PIXEL_CHANNEL_THRESHOLD = 24

# Changed pixels closer than this are merged into one region (e.g. all letters
# of a changed word become one region instead of one region per letter).
MERGE_DISTANCE_PX = 6

# Regions smaller than this many changed pixels are dropped as specks.
MIN_CHANGED_PIXELS_PER_REGION = 16

# Color used to pad the smaller screenshot when page sizes differ. Anything
# that differs from both images is fine; magenta almost never appears in real UIs.
PAD_COLOR = (255, 0, 255)


@dataclass
class PixelDiffResult:
    regions: list[Box]
    changed_pixel_count: int
    total_pixel_count: int
    diff_image_path: str
    # The boolean changed-pixel mask (H, W) and both padded images. Kept in
    # memory (never serialized) because the layered pipeline needs them to
    # decide which regions the structure layer already explains.
    mask: np.ndarray
    base_pixels: np.ndarray
    head_pixels: np.ndarray
    # (height, width) of the area BOTH screenshots cover, before padding. Outside it
    # one version has no page at all, so a "difference" there is the page-size change.
    common_size: tuple[int, int] = (0, 0)


def _load_rgb(path: str) -> np.ndarray:
    # Convert to RGB so screenshots with/without an alpha channel compare cleanly.
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.int16)


def _pad_to(image: np.ndarray, height: int, width: int) -> np.ndarray:
    """Pad `image` at the bottom/right to (height, width) with PAD_COLOR."""
    padded = np.empty((height, width, 3), dtype=np.int16)
    padded[:, :] = PAD_COLOR
    padded[: image.shape[0], : image.shape[1]] = image
    return padded


def changed_pixel_mask(base: np.ndarray, head: np.ndarray, threshold: float = PIXELMATCH_THRESHOLD) -> np.ndarray:
    """Boolean mask (H, W): True where pixelmatch says base and head differ.

    Both inputs must already have the same shape (H, W, 3), values 0-255.
    """
    # Step 1: refuse mismatched shapes ourselves. The C++ binding signals bad input by
    #   returning -1, not by raising, and an unchecked -1 would read as "nothing changed".
    if base.shape != head.shape or base.ndim != 3 or base.shape[2] != 3:
        raise ValueError(f"need two (H, W, 3) images of the same shape, got {base.shape} and {head.shape}")

    # Step 2: the binding wants contiguous 8-bit RGBA buffers (opaque alpha, like PIL's RGB->RGBA).
    def to_rgba(image: np.ndarray) -> np.ndarray:
        opaque = np.full(image.shape[:2] + (1,), 255, dtype=np.uint8)
        return np.ascontiguousarray(np.concatenate([image.astype(np.uint8), opaque], axis=2))

    base_rgba, head_rgba = to_rgba(base), to_rgba(head)
    # Step 3: diffMask=True draws ONLY real differences into a transparent output
    #   (anti-aliased pixels and unchanged pixels stay transparent).
    output = np.zeros_like(base_rgba)
    options = PixelmatchOptions()
    options.threshold = threshold
    options.diffMask = True
    changed_count = pixelmatch(base_rgba, head_rgba, output=output, options=options)
    if changed_count < 0:
        raise ValueError("pixelmatch rejected the images (shape or buffer layout)")
    # Step 4: a pixel changed iff pixelmatch painted it (alpha > 0).
    return output[:, :, 3] > 0


def group_into_regions(
    mask: np.ndarray,
    merge_distance_px: int = MERGE_DISTANCE_PX,
    min_changed_pixels: int = MIN_CHANGED_PIXELS_PER_REGION,
) -> list[Box]:
    """Turn a changed-pixel mask into a list of bounding boxes, one per region."""
    if not mask.any():
        return []

    # Step 1: dilate (grow) the mask so nearby changed pixels touch and merge.
    kernel_size = 2 * merge_distance_px + 1
    kernel = np.ones((kernel_size, kernel_size), dtype=np.uint8)
    merged = cv2.dilate(mask.astype(np.uint8), kernel)

    # Step 2: label connected blobs of the merged mask.
    label_count, labels = cv2.connectedComponents(merged, connectivity=8)

    # Step 3: for each blob, take the bounding box of the ORIGINAL changed
    #   pixels inside it (not the dilated ones, which would inflate the box).
    #   Done in one pass over the changed pixels (not one pass per blob),
    #   because a noisy page can have hundreds of blobs.
    ys, xs = np.nonzero(mask)
    pixel_labels = labels[ys, xs]                      # which blob each changed pixel belongs to
    counts = np.bincount(pixel_labels, minlength=label_count)
    min_x = np.full(label_count, np.iinfo(np.int64).max)
    min_y = np.full(label_count, np.iinfo(np.int64).max)
    max_x = np.full(label_count, -1)
    max_y = np.full(label_count, -1)
    np.minimum.at(min_x, pixel_labels, xs)
    np.minimum.at(min_y, pixel_labels, ys)
    np.maximum.at(max_x, pixel_labels, xs)
    np.maximum.at(max_y, pixel_labels, ys)

    regions: list[Box] = []
    for label in range(1, label_count):  # label 0 is the background
        if counts[label] < min_changed_pixels:
            continue
        regions.append(
            Box(x=int(min_x[label]), y=int(min_y[label]),
                w=int(max_x[label] - min_x[label] + 1), h=int(max_y[label] - min_y[label] + 1))
        )

    # Sort top-to-bottom, left-to-right so output order is deterministic.
    regions.sort(key=lambda box: (box.y, box.x))
    return regions


def diff_screenshots(base_path: str, head_path: str, diff_image_path: Path | None) -> PixelDiffResult:
    """Compare two screenshots; write a diff image (unless path is None); return the changed regions."""
    base = _load_rgb(base_path)
    head = _load_rgb(head_path)
    common_size = (min(base.shape[0], head.shape[0]), min(base.shape[1], head.shape[1]))

    # Step 1: make both images the same size. If the head page got taller,
    #   the extra strip is compared against padding, so it counts as changed.
    height = max(base.shape[0], head.shape[0])
    width = max(base.shape[1], head.shape[1])
    base = _pad_to(base, height, width)
    head = _pad_to(head, height, width)

    # Step 2: find changed pixels and group them.
    mask = changed_pixel_mask(base, head)
    regions = group_into_regions(mask)

    # Step 3: evidence image = head, changed pixels tinted red, regions outlined.
    #   Skipped when no path is given (the noise experiment renders 100s of pairs).
    if diff_image_path is not None:
        evidence = head.astype(np.uint8).copy()
        evidence[mask] = (0.5 * evidence[mask] + 0.5 * np.array([255, 0, 0])).astype(np.uint8)
        for box in regions:
            top_left = (int(box.x) - 2, int(box.y) - 2)
            bottom_right = (int(box.x + box.w) + 1, int(box.y + box.h) + 1)
            cv2.rectangle(evidence, top_left, bottom_right, color=(255, 0, 0), thickness=2)
        diff_image_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(evidence).save(diff_image_path)

    return PixelDiffResult(
        regions=regions,
        changed_pixel_count=int(mask.sum()),
        total_pixel_count=int(mask.size),
        diff_image_path=str(diff_image_path) if diff_image_path is not None else "",
        mask=mask,
        base_pixels=base,
        head_pixels=head,
        common_size=common_size,
    )

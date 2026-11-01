"""Tests for CLIP preprocessing and embedding on decoded BGR arrays."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from core.inference.clip import (
    CLIP_INPUT_NAME,
    CLIP_INPUT_SIZE,
    CLIP_MEAN,
    FrameMode,
    embed_image,
    l2_normalize,
    preprocess,
)
from core.loader.image_loader import load_image

SHAPE = (1, 3, CLIP_INPUT_SIZE, CLIP_INPUT_SIZE)
LIMITS = {"max_file_size_bytes": 50_000_000, "max_dimension": 30_000}


class FakeSession:
    def __init__(self, output: np.ndarray) -> None:
        self.output = output
        self.feeds: list[dict[str, Any]] = []

    def run(self, output_names: list[str] | None, input_feed: dict[str, Any]) -> list[Any]:
        self.feeds.append(input_feed)
        return [self.output]


# --- Happy path ---


@pytest.mark.parametrize("mode", list(FrameMode))
def test_preprocess_shape_dtype_and_mean_colour_is_zero(mode: FrameMode) -> None:
    mean_bgr = np.round(CLIP_MEAN[::-1] * 255).astype(np.uint8)
    image = np.broadcast_to(mean_bgr, (300, 400, 3)).copy()
    tensor = preprocess(image, mode)
    assert tensor.shape == SHAPE
    assert tensor.dtype == np.float32
    assert tensor.flags["C_CONTIGUOUS"]
    assert np.abs(tensor).max() < 0.01


def test_preprocess_converts_bgr_to_rgb() -> None:
    red_bgr = np.zeros((64, 64, 3), dtype=np.uint8)
    red_bgr[:, :, 2] = 255
    tensor = preprocess(red_bgr)
    r, g, b = (float(tensor[0, c].mean()) for c in range(3))
    assert r > 1.5 and g < -1.5 and b < -1.0


def test_preprocess_does_not_mutate_input() -> None:
    image = np.random.default_rng(0).integers(0, 256, (120, 80, 3), dtype=np.uint8)
    before = image.copy()
    preprocess(image, FrameMode.CENTER_CROP)
    preprocess(image, FrameMode.PAD)
    assert np.array_equal(image, before)


def test_center_crop_drops_top_band_pad_keeps_it() -> None:
    """Tall portrait with a white top band: only pad mode sees the band."""
    image = np.zeros((1000, 250, 3), dtype=np.uint8)
    image[:100] = 255
    cropped = preprocess(image, FrameMode.CENTER_CROP)
    padded = preprocess(image, FrameMode.PAD)
    assert cropped.max() < 0.0  # all black -> below the mean everywhere
    assert padded.max() > 1.5


def test_pad_letterbox_is_mean_colour() -> None:
    image = np.zeros((224, 448, 3), dtype=np.uint8)
    padded = preprocess(image, FrameMode.PAD)
    assert np.abs(padded[0, :, 0, :]).max() < 0.01  # top rows are padding
    assert padded[0, :, CLIP_INPUT_SIZE // 2, :].max() < -1.0  # middle row is black content


def test_embed_image_returns_unit_float32_and_feeds_pixel_values() -> None:
    session = FakeSession(np.array([[3.0, 4.0, 0.0]], dtype=np.float32))
    image = np.full((50, 50, 3), 128, dtype=np.uint8)
    embedding = embed_image(session, image)
    assert embedding is not None
    assert embedding.dtype == np.float32
    assert np.allclose(embedding, [0.6, 0.8, 0.0])
    assert list(session.feeds[0]) == [CLIP_INPUT_NAME]
    assert session.feeds[0][CLIP_INPUT_NAME].shape == SHAPE


def test_preprocess_real_decoded_file(synthetic_valid_image: Path) -> None:
    image = load_image(synthetic_valid_image, **LIMITS)
    assert image is not None
    assert preprocess(image).shape == SHAPE


# --- Corrupted (unusable model output / empty arrays) ---


@pytest.mark.parametrize(
    "output", [np.zeros((1, 4), np.float32), np.array([[np.nan, 1.0]], np.float32)]
)
def test_embed_image_unusable_output_returns_none(output: np.ndarray) -> None:
    image = np.full((32, 32, 3), 10, dtype=np.uint8)
    assert embed_image(FakeSession(output), image) is None


def test_l2_normalize_rejects_inf() -> None:
    assert l2_normalize(np.array([np.inf, 1.0])) is None


@pytest.mark.parametrize("shape", [(0, 10, 3), (10, 0, 3)])
def test_preprocess_empty_array_raises(shape: tuple[int, int, int]) -> None:
    with pytest.raises(ValueError):
        preprocess(np.zeros(shape, dtype=np.uint8))


# --- Invalid type ---


@pytest.mark.parametrize(
    "image",
    [
        np.zeros((10, 10), dtype=np.uint8),
        np.zeros((10, 10, 4), dtype=np.uint8),
        np.zeros((10, 10, 3), dtype=np.float32),
    ],
)
def test_preprocess_rejects_wrong_layout_or_dtype(image: np.ndarray) -> None:
    with pytest.raises(ValueError):
        preprocess(image)


# --- Edge cases ---


@pytest.mark.parametrize("mode", list(FrameMode))
def test_preprocess_one_pixel(mode: FrameMode) -> None:
    assert preprocess(np.full((1, 1, 3), 200, dtype=np.uint8), mode).shape == SHAPE


@pytest.mark.parametrize("mode", list(FrameMode))
@pytest.mark.parametrize("shape", [(1, 20000, 3), (20000, 1, 3)])
def test_preprocess_extreme_aspect_ratio(mode: FrameMode, shape: tuple[int, int, int]) -> None:
    tensor = preprocess(np.full(shape, 90, dtype=np.uint8), mode)
    assert tensor.shape == SHAPE
    assert np.all(np.isfinite(tensor))


def test_preprocess_extreme_aspect_fixture(extreme_aspect_ratio_image: Path) -> None:
    image = load_image(extreme_aspect_ratio_image, **LIMITS)
    assert image is not None
    for mode in FrameMode:
        assert preprocess(image, mode).shape == SHAPE

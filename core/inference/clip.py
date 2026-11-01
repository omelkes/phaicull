"""CLIP image preprocessing and embedding on an already-decoded BGR array (DEC-007).

Matches the CLIP ViT-B/32 image processor (224 px, RGB, CLIP mean/std, NCHW float32) with two
framing modes: ``center_crop`` (standard CLIP; tall portraits and long screenshots lose their
top and bottom) and ``pad`` (whole frame letterboxed to a square with the CLIP mean colour,
which normalizes to 0). The input array is never modified.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Protocol

import cv2
import numpy as np

CLIP_INPUT_SIZE = 224
CLIP_INPUT_NAME = "pixel_values"
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
_PAD_RGB = tuple(int(round(float(c) * 255)) for c in CLIP_MEAN)


class FrameMode(StrEnum):
    CENTER_CROP = "center_crop"
    PAD = "pad"


class OnnxSession(Protocol):
    """The part of ``onnxruntime.InferenceSession`` used here (lets tests pass a fake)."""

    def run(self, output_names: list[str] | None, input_feed: dict[str, Any]) -> list[Any]: ...


def _resize(image: np.ndarray, width: int, height: int) -> np.ndarray:
    downscale = width * height < image.shape[0] * image.shape[1]
    interpolation = cv2.INTER_AREA if downscale else cv2.INTER_CUBIC
    resized: np.ndarray = cv2.resize(image, (width, height), interpolation=interpolation)
    return resized


def preprocess(image_bgr: np.ndarray, mode: FrameMode = FrameMode.CENTER_CROP) -> np.ndarray:
    """Return a ``(1, 3, 224, 224)`` float32 CLIP input tensor for a decoded BGR uint8 image.

    Raises:
        ValueError: if the array is not ``(H, W, 3)`` uint8 with ``H, W >= 1``.
    """
    if (
        image_bgr.ndim != 3
        or image_bgr.shape[2] != 3
        or image_bgr.dtype != np.uint8
        or image_bgr.shape[0] < 1
        or image_bgr.shape[1] < 1
    ):
        raise ValueError(
            f"expected (H, W, 3) uint8 BGR image, got shape={image_bgr.shape} "
            f"dtype={image_bgr.dtype}"
        )
    height, width = image_bgr.shape[:2]
    size = CLIP_INPUT_SIZE

    if mode is FrameMode.CENTER_CROP:
        side = min(height, width)
        top, left = (height - side) // 2, (width - side) // 2
        square = _resize(image_bgr[top : top + side, left : left + side], size, size)
    else:
        scale = size / max(height, width)
        new_w = min(size, max(1, round(width * scale)))
        new_h = min(size, max(1, round(height * scale)))
        resized = _resize(image_bgr, new_w, new_h)
        square = np.empty((size, size, 3), dtype=np.uint8)
        square[:] = _PAD_RGB[::-1]
        top, left = (size - new_h) // 2, (size - new_w) // 2
        square[top : top + new_h, left : left + new_w] = resized

    rgb = square[:, :, ::-1].astype(np.float32) / 255.0
    normalized = (rgb - CLIP_MEAN) / CLIP_STD
    tensor: np.ndarray = np.ascontiguousarray(normalized.transpose(2, 0, 1)[np.newaxis])
    return tensor


def l2_normalize(vector: np.ndarray) -> np.ndarray | None:
    """Unit-length float32 copy of ``vector``, or ``None`` if it is zero or non-finite."""
    vec = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vec))
    if not np.isfinite(norm) or norm == 0.0:
        return None
    normalized: np.ndarray = vec / np.float32(norm)
    return normalized


def embed_image(
    session: OnnxSession, image_bgr: np.ndarray, mode: FrameMode = FrameMode.CENTER_CROP
) -> np.ndarray | None:
    """L2-normalized float32 CLIP image embedding, or ``None`` if the model output is unusable."""
    (embeds, *_rest) = session.run(None, {CLIP_INPUT_NAME: preprocess(image_bgr, mode)})
    return l2_normalize(np.asarray(embeds)[0])

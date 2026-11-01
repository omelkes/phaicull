"""Tests for label set v1 prompts and the committed prompt-embedding file."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from core.labeling.prompts import (
    CLIP_MODEL_ID,
    DEFAULT_PROMPT_FILE,
    LABEL_SET_V1,
    LABELS_V1,
    PROMPTS_V1,
    PromptFileError,
    encode_vector,
    load_prompt_embeddings,
)

FETCH_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "fetch_models.py"


def _load_fetch_models() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fetch_models", FETCH_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _unit(seed: int, dim: int = 8) -> np.ndarray:
    vec = np.random.default_rng(seed).normal(size=dim).astype(np.float32)
    return vec / np.linalg.norm(vec)


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model_id": CLIP_MODEL_ID,
        "label_set": LABEL_SET_V1,
        "visual_sha256": ["abc"],
        "text_sha256": "def",
        "dim": 8,
        "prompts": [
            {
                "label": label,
                "text": f"a photo of {label}",
                "embedding_b64": encode_vector(_unit(i)),
            }
            for i, label in enumerate(LABELS_V1)
        ],
    }
    payload.update(overrides)
    return payload


def _write(tmp_path: Path, payload: dict[str, Any]) -> Path:
    path = tmp_path / "prompts.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# --- Happy path ---


def test_shipped_prompt_file_matches_prompts_and_pinned_models() -> None:
    prompts = load_prompt_embeddings(DEFAULT_PROMPT_FILE)
    assert prompts.model_id == CLIP_MODEL_ID
    assert prompts.label_set == LABEL_SET_V1
    expected = [(label, text) for label, texts in PROMPTS_V1.items() for text in texts]
    assert list(zip(prompts.labels, prompts.texts, strict=True)) == expected
    assert prompts.vectors.shape == (len(expected), 512)

    fetch_models = _load_fetch_models()
    pinned_visual = {f.sha256 for f in fetch_models.FILES if f.local.startswith("clip_visual")}
    assert set(prompts.visual_sha256) == pinned_visual
    for sha in pinned_visual:
        assert prompts.matches_visual(sha)
    assert not prompts.matches_visual("0" * 64)


def test_label_centroids_are_unit_vectors_for_every_label(tmp_path: Path) -> None:
    centroids = load_prompt_embeddings(_write(tmp_path, _payload())).label_centroids()
    assert list(centroids) == list(LABELS_V1)
    for vec in centroids.values():
        assert vec.dtype == np.float32
        assert np.isclose(np.linalg.norm(vec), 1.0, atol=1e-5)


def test_encode_vector_round_trips_float32_exactly(tmp_path: Path) -> None:
    loaded = load_prompt_embeddings(_write(tmp_path, _payload()))
    assert np.array_equal(loaded.vectors[0], _unit(0))


# --- Corrupted ---


def test_zero_byte_file_raises(zero_byte_file: Path) -> None:
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(zero_byte_file)


def test_truncated_json_raises(tmp_path: Path) -> None:
    path = tmp_path / "prompts.json"
    path.write_text(json.dumps(_payload())[:200], encoding="utf-8")
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(path)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(tmp_path / "nope.json")


@pytest.mark.parametrize(
    "embedding_b64",
    ["not base64!!", encode_vector(np.ones(4, np.float32) / 2)],  # bad chars, wrong length
)
def test_bad_vector_bytes_raise(tmp_path: Path, embedding_b64: str) -> None:
    payload = _payload()
    payload["prompts"][0]["embedding_b64"] = embedding_b64
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(_write(tmp_path, payload))


@pytest.mark.parametrize("vector", [np.full(8, 2.0, np.float32), np.full(8, np.nan, np.float32)])
def test_non_unit_or_nan_vector_raises(tmp_path: Path, vector: np.ndarray) -> None:
    payload = _payload()
    payload["prompts"][0]["embedding_b64"] = encode_vector(vector)
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(_write(tmp_path, payload))


# --- Invalid type ---


def test_non_json_file_raises(non_image_file: Path) -> None:
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(non_image_file)


@pytest.mark.parametrize(
    "overrides",
    [
        {"label_set": "v2"},
        {"visual_sha256": []},
        {"dim": 0},
        {"extra_field": 1},
    ],
)
def test_schema_violations_raise(tmp_path: Path, overrides: dict[str, Any]) -> None:
    with pytest.raises(PromptFileError):
        load_prompt_embeddings(_write(tmp_path, _payload(**overrides)))


# --- Edge cases ---


def test_missing_label_raises(tmp_path: Path) -> None:
    payload = _payload()
    payload["prompts"] = [p for p in payload["prompts"] if p["label"] != "other"]
    with pytest.raises(PromptFileError, match="missing"):
        load_prompt_embeddings(_write(tmp_path, payload))


def test_unknown_label_raises(tmp_path: Path) -> None:
    payload = _payload()
    payload["prompts"][0]["label"] = "pets"
    with pytest.raises(PromptFileError, match="unknown"):
        load_prompt_embeddings(_write(tmp_path, payload))


def test_prompt_texts_are_unique_ascii() -> None:
    texts = [text for texts in PROMPTS_V1.values() for text in texts]
    assert len(texts) == len(set(texts))
    assert all(text.isascii() for text in texts)
    assert set(PROMPTS_V1) == set(LABELS_V1)

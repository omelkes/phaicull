"""Tests for worker-cached ONNX Runtime session loader."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import numpy as np
import onnxruntime as ort
import pytest
from loguru import logger

import core.inference.session as session_mod
from core.inference import clear_session_cache, get_session, resolve_model_path


@pytest.fixture(autouse=True)
def _reset_session_cache() -> Generator[None, None, None]:
    """Ensure every test starts and ends with a clean ONNX session cache."""
    clear_session_cache()
    yield
    clear_session_cache()


def test_get_session_loads_and_runs_synthetic_onnx(tiny_onnx_model: Path) -> None:
    """Happy path: loads a tiny synthetic .onnx model on CPU with 1 thread and runs inference."""
    session = get_session(tiny_onnx_model)
    assert session is not None
    assert session.get_providers() == ["CPUExecutionProvider"]

    opts = session.get_session_options()
    assert opts.intra_op_num_threads == 1
    assert opts.inter_op_num_threads == 1
    assert opts.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL

    x = np.array([[0.25, -0.5, 1.0, 2.0]], dtype=np.float32)
    (y,) = session.run(["y"], {"x": x})
    assert np.allclose(x, y)


def test_get_session_caches_per_resolved_path(tiny_onnx_model: Path) -> None:
    """Repeated calls for the same model return the cached InferenceSession instance."""
    first = get_session(tiny_onnx_model)
    second = get_session(tiny_onnx_model.name, models_dir=tiny_onnx_model.parent)
    assert first is not None
    assert first is second

    clear_session_cache()
    third = get_session(tiny_onnx_model)
    assert third is not None
    assert third is not first


def test_get_session_resets_cache_when_pid_changes(
    tiny_onnx_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the PID changes (e.g. across process boundaries), the cache is cleared."""
    first = get_session(tiny_onnx_model)
    assert first is not None

    monkeypatch.setattr(session_mod.os, "getpid", lambda: -99999)
    second = get_session(tiny_onnx_model)
    assert second is not None
    assert second is not first


def test_get_session_missing_model_returns_none_and_warns_once(tmp_path: Path) -> None:
    """Missing model weights return None and emit exactly one WARNING per model path."""
    warnings: list[str] = []
    sink_id = logger.add(lambda msg: warnings.append(str(msg)), level="WARNING")
    try:
        missing = tmp_path / "does_not_exist.onnx"
        assert get_session(missing) is None
        assert get_session(missing) is None
        assert get_session("does_not_exist.onnx", models_dir=tmp_path) is None
    finally:
        logger.remove(sink_id)

    assert len(warnings) == 1
    assert "ONNX model not found" in warnings[0]


def test_get_session_directory_path_returns_none_and_warns_once(tmp_path: Path) -> None:
    """Passing a directory instead of a file returns None and logs one WARNING."""
    warnings: list[str] = []
    sink_id = logger.add(lambda msg: warnings.append(str(msg)), level="WARNING")
    try:
        assert get_session(tmp_path) is None
        assert get_session(tmp_path) is None
    finally:
        logger.remove(sink_id)

    assert len(warnings) == 1


def test_get_session_corrupted_or_invalid_model_returns_none_and_warns_once(
    zero_byte_file: Path, non_image_file: Path
) -> None:
    """Corrupted (zero-byte) and invalid (non-ONNX text) files return None without raising."""
    warnings: list[str] = []
    sink_id = logger.add(lambda msg: warnings.append(str(msg)), level="WARNING")
    try:
        assert get_session(zero_byte_file) is None
        assert get_session(zero_byte_file) is None
        assert get_session(non_image_file) is None
        assert get_session(non_image_file) is None
    finally:
        logger.remove(sink_id)

    assert len(warnings) == 2
    assert all("Failed to load ONNX model" in w for w in warnings)


def test_get_session_disabled_returns_none_without_warning_or_loading(
    tiny_onnx_model: Path, tmp_path: Path
) -> None:
    """When enabled=False (heavy_features_enabled opt-out), returns None quietly."""
    warnings: list[str] = []
    sink_id = logger.add(lambda msg: warnings.append(str(msg)), level="WARNING")
    try:
        assert get_session(tiny_onnx_model, enabled=False) is None
        assert get_session(tmp_path / "missing.onnx", enabled=False) is None
    finally:
        logger.remove(sink_id)

    assert warnings == []
    assert session_mod._SESSION_CACHE == {}


def test_resolve_model_path_relative_and_absolute(tmp_path: Path) -> None:
    """resolve_model_path resolves relative names under models_dir and keeps absolute paths."""
    rel = resolve_model_path("clip_visual.onnx", models_dir=tmp_path)
    assert rel == (tmp_path / "clip_visual.onnx").resolve()

    abs_path = (tmp_path / "sub" / "model.onnx").resolve()
    assert resolve_model_path(abs_path, models_dir=tmp_path) == abs_path

"""Worker-cached ONNX Runtime session loader.

Loads local ``.onnx`` model weights once per worker process on CPU with
``intra_op_num_threads=1`` and ``inter_op_num_threads=1`` (since parallelism is
across files via ProcessPoolExecutor). Missing or unreadable model weights
return ``None`` and emit a single ``WARNING`` per model path per process so
scans degrade gracefully without log spam.
"""

from __future__ import annotations

import os
from pathlib import Path

import onnxruntime as ort
from loguru import logger

from core.config import DEFAULT_MODELS_DIR, resolve_model_path

_CACHE_PID: int | None = None
_SESSION_CACHE: dict[Path, ort.InferenceSession] = {}
_WARNED_MODELS: set[Path] = set()


def _ensure_process_local_cache() -> None:
    """Reset the cache if called from a different process than the one that populated it."""
    global _CACHE_PID
    pid = os.getpid()
    if _CACHE_PID != pid:
        _SESSION_CACHE.clear()
        _WARNED_MODELS.clear()
        _CACHE_PID = pid


def get_session(
    model_path: str | Path,
    *,
    models_dir: Path = DEFAULT_MODELS_DIR,
    enabled: bool = True,
) -> ort.InferenceSession | None:
    """Return a cached CPU ``InferenceSession`` for ``model_path``, or ``None``.

    Args:
        model_path: Model filename (resolved under ``models_dir``) or path to an ``.onnx`` file.
        models_dir: Base directory for relative model filenames (defaults to ``.models/``).
        enabled: When ``False`` (e.g. ``heavy_features_enabled = false``), returns ``None``
            immediately without loading weights or logging a warning.

    Returns:
        Cached ``ort.InferenceSession`` configured with ``CPUExecutionProvider`` and
        single-threaded execution, or ``None`` if disabled, missing, or invalid.
    """
    if not enabled:
        return None

    _ensure_process_local_cache()
    resolved = resolve_model_path(model_path, models_dir=models_dir)

    cached = _SESSION_CACHE.get(resolved)
    if cached is not None:
        return cached

    if not resolved.is_file():
        if resolved not in _WARNED_MODELS:
            _WARNED_MODELS.add(resolved)
            logger.warning("ONNX model not found at {}; skipping inference", resolved)
        return None

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL

    try:
        session = ort.InferenceSession(
            str(resolved),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
    except Exception as exc:
        if resolved not in _WARNED_MODELS:
            _WARNED_MODELS.add(resolved)
            logger.warning("Failed to load ONNX model at {}: {}", resolved, exc)
        return None

    _SESSION_CACHE[resolved] = session
    return session


def clear_session_cache() -> None:
    """Clear cached ONNX sessions and warning deduplication state for the current process."""
    global _CACHE_PID
    _SESSION_CACHE.clear()
    _WARNED_MODELS.clear()
    _CACHE_PID = None

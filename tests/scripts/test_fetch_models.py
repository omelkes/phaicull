"""Tests for scripts/fetch_models.py (offline: downloads from file:// URLs)."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "fetch_models.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fetch_models", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


fm = _load()


@pytest.fixture
def source(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    (src / "onnx").mkdir(parents=True)
    (src / "onnx" / "vision.onnx").write_bytes(b"vision-weights")
    (src / "vocab.json").write_bytes(b'{"a": 1}')
    return src


def _spec(remote: str, local: str, data: bytes, *, text_only: bool = False) -> object:
    return fm.ModelFile(remote, local, len(data), hashlib.sha256(data).hexdigest(), text_only)


def test_pinned_files_have_sha256_and_size() -> None:
    assert fm.HF_REVISION in fm.HF_BASE_URL
    for spec in fm.FILES:
        assert len(spec.sha256) == 64 and spec.size > 0
    assert {f.local for f in fm.FILES if not f.text_only} == {
        "clip_visual.onnx",
        "clip_visual_int8.onnx",
    }


# --- Happy path ---


def test_fetch_downloads_and_verifies(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = (
        _spec("onnx/vision.onnx", "clip_visual.onnx", b"vision-weights"),
        _spec("vocab.json", "clip_vocab.json", b'{"a": 1}', text_only=True),
    )
    monkeypatch.setattr(fm, "FILES", files)
    dest = tmp_path / "models"

    assert fm.fetch(dest, include_text=False, base_url=source.as_uri()) == []
    assert (dest / "clip_visual.onnx").read_bytes() == b"vision-weights"
    assert not (dest / "clip_vocab.json").exists()

    assert fm.fetch(dest, include_text=True, base_url=source.as_uri()) == []
    assert (dest / "clip_vocab.json").read_bytes() == b'{"a": 1}'


def test_fetch_skips_verified_file_without_downloading(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fm, "FILES", (_spec("onnx/vision.onnx", "v.onnx", b"vision-weights"),))
    dest = tmp_path / "models"
    assert fm.fetch(dest, include_text=False, base_url=source.as_uri()) == []
    (source / "onnx" / "vision.onnx").unlink()
    assert fm.fetch(dest, include_text=False, base_url=source.as_uri()) == []


# --- Corrupted ---


def test_checksum_mismatch_leaves_no_file(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = fm.ModelFile("onnx/vision.onnx", "v.onnx", len(b"vision-weights"), "0" * 64)
    monkeypatch.setattr(fm, "FILES", (bad,))
    dest = tmp_path / "models"
    errors = fm.fetch(dest, include_text=False, base_url=source.as_uri())
    assert len(errors) == 1 and "sha256" in errors[0]
    assert list(dest.iterdir()) == []


def test_size_mismatch_and_corrupted_existing_file_is_replaced(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec("onnx/vision.onnx", "v.onnx", b"vision-weights")
    monkeypatch.setattr(fm, "FILES", (spec,))
    dest = tmp_path / "models"
    dest.mkdir()
    (dest / "v.onnx").write_bytes(b"truncated")
    assert not fm.is_verified(dest / "v.onnx", spec)
    assert fm.fetch(dest, include_text=False, base_url=source.as_uri()) == []
    assert fm.is_verified(dest / "v.onnx", spec)


# --- Invalid / missing source ---


def test_missing_remote_reports_error(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fm, "FILES", (_spec("onnx/missing.onnx", "m.onnx", b"x"),))
    dest = tmp_path / "models"
    errors = fm.fetch(dest, include_text=False, base_url=source.as_uri())
    assert len(errors) == 1
    assert not (dest / "m.onnx").exists()
    assert not (dest / "m.onnx.part").exists()


# --- Edge cases ---


def test_empty_file_spec(source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (source / "empty.bin").write_bytes(b"")
    monkeypatch.setattr(fm, "FILES", (_spec("empty.bin", "empty.bin", b""),))
    dest = tmp_path / "models"
    assert fm.fetch(dest, include_text=False, base_url=source.as_uri()) == []
    assert (dest / "empty.bin").read_bytes() == b""

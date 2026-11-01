"""Tests for scripts/build_prompt_embeddings.py (tokenizer + prompt file writer)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from core.config import DEFAULT_MODELS_DIR
from core.labeling.prompts import LABELS_V1, load_prompt_embeddings

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_prompt_embeddings.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_prompt_embeddings", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bp = _load()


def _tiny_tokenizer() -> Any:
    vocab = {"c": 1, "a": 2, "t</w>": 3, "ca": 4, "cat</w>": 5, "a</w>": 6, "!</w>": 7}
    merges = [("c", "a"), ("ca", "t</w>")]
    return bp.ClipTokenizer(vocab, merges)


class FakeTextSession:
    """Deterministic 'text encoder': one unit-ish vector per distinct input_ids sequence."""

    def run(self, output_names: list[str] | None, input_feed: dict[str, Any]) -> list[Any]:
        ids = input_feed["input_ids"]
        assert ids.dtype == np.int64 and ids.shape[0] == 1
        seed = int(sum(int(x) * (i + 1) for i, x in enumerate(ids[0])))
        vec = np.random.default_rng(seed).normal(size=(1, 16)).astype(np.float32) * 7
        return [vec]


# --- Happy path ---


def test_bpe_merges_by_rank_and_wraps_bos_eos() -> None:
    tok = _tiny_tokenizer()
    assert tok.bpe("cat") == ["cat</w>"]
    assert tok.encode("cat") == [bp.BOS_ID, 5, bp.EOS_ID]
    assert tok.encode("CAT  a!") == [bp.BOS_ID, 5, 6, 7, bp.EOS_ID]


def test_build_prompt_file_round_trips_through_loader(tmp_path: Path) -> None:
    prompts = {label: (f"{label} one", f"{label} two") for label in LABELS_V1}
    vocab = {"<w>": 0}
    tok = bp.ClipTokenizer(vocab, [])
    tok.encode = lambda text: [bp.BOS_ID, len(text), bp.EOS_ID]  # type: ignore[method-assign]
    payload = bp.build_prompt_file(
        FakeTextSession(), tok, visual_sha256=["v1", "v2"], text_sha256="t", prompts=prompts
    )
    path = tmp_path / "p.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_prompt_embeddings(path)
    assert loaded.visual_sha256 == ("v1", "v2")
    assert loaded.vectors.shape == (10, 16)
    assert np.allclose(np.linalg.norm(loaded.vectors, axis=1), 1.0, atol=1e-5)


@pytest.mark.skipif(
    not (DEFAULT_MODELS_DIR / "clip_vocab.json").is_file(),
    reason="real CLIP vocab not fetched (scripts/fetch_models.py --text)",
)
def test_real_vocab_matches_known_clip_ids() -> None:
    tok = bp.ClipTokenizer.from_files(
        DEFAULT_MODELS_DIR / "clip_vocab.json", DEFAULT_MODELS_DIR / "clip_merges.txt"
    )
    assert tok.encode("a photo of a cat") == [49406, 320, 1125, 539, 320, 2368, 49407]


# --- Corrupted ---


def test_unusable_text_vector_raises() -> None:
    class ZeroSession:
        def run(self, output_names: list[str] | None, input_feed: dict[str, Any]) -> list[Any]:
            return [np.zeros((1, 4), np.float32)]

    with pytest.raises(ValueError):
        bp.embed_texts(ZeroSession(), _tiny_tokenizer(), ["cat"])


# --- Invalid type ---


def test_token_outside_vocab_raises_keyerror() -> None:
    with pytest.raises(KeyError):
        _tiny_tokenizer().encode("dog")


# --- Edge cases ---


def test_long_text_truncates_to_context_keeping_eos() -> None:
    ids = _tiny_tokenizer().encode("cat " * 200)
    assert len(ids) == bp.CONTEXT_LENGTH
    assert ids[0] == bp.BOS_ID and ids[-1] == bp.EOS_ID


def test_empty_text_is_bos_eos() -> None:
    assert _tiny_tokenizer().encode("   ") == [bp.BOS_ID, bp.EOS_ID]


def test_clean_text_unescapes_and_collapses_whitespace() -> None:
    assert bp.clean_text("  A &amp;amp;\n\tB ") == "a & b"


def test_bytes_to_unicode_is_a_bijection() -> None:
    mapping = bp.bytes_to_unicode()
    assert len(mapping) == 256 and len(set(mapping.values())) == 256

"""Build the committed CLIP prompt-embedding file for label set v1 (developer step, offline).

    uv run python scripts/fetch_models.py --text
    uv run python scripts/build_prompt_embeddings.py

Reads the text encoder and tokenizer files from .models/, embeds every prompt in
`core.labeling.prompts.PROMPTS_V1`, and writes `core/labeling/clip_vit_b32_prompts_v1.json`
stamped with the SHA-256 of each visual model it is valid for (the visual encoders that share
this text encoder's embedding space). Re-run whenever the prompts or the pinned models change.

The tokenizer is a small pure-Python port of CLIP's byte-level BPE (lower-cased, NFC, no ftfy);
prompts are plain ASCII, so that is exact for them. `ClipTokenizer.encode` is the only entry
point, so it can be swapped for Hugging Face `tokenizers` without touching the rest.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import numpy as np
import typer

from core.config import DEFAULT_MODELS_DIR
from core.inference import get_session
from core.inference.clip import OnnxSession, l2_normalize
from core.labeling.prompts import (
    CLIP_MODEL_ID,
    DEFAULT_PROMPT_FILE,
    LABEL_SET_V1,
    PROMPTS_V1,
    encode_vector,
)

BOS_ID = 49406
EOS_ID = 49407
CONTEXT_LENGTH = 77
_TOKEN_RE = re.compile(
    r"<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|\d|(?:[^\s\w]|_)+",
    re.IGNORECASE,
)

app = typer.Typer(add_completion=False)


@lru_cache(maxsize=1)
def bytes_to_unicode() -> dict[int, str]:
    """GPT-2/CLIP reversible byte -> printable unicode mapping."""
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, (chr(c) for c in cs), strict=True))


def clean_text(text: str) -> str:
    text = html.unescape(html.unescape(unicodedata.normalize("NFC", text)))
    return re.sub(r"\s+", " ", text).strip().lower()


class ClipTokenizer:
    def __init__(self, vocab: dict[str, int], merges: list[tuple[str, str]]) -> None:
        self.vocab = vocab
        self.ranks = {pair: i for i, pair in enumerate(merges)}
        self._byte_map = bytes_to_unicode()

    @classmethod
    def from_files(cls, vocab_path: Path, merges_path: Path) -> ClipTokenizer:
        vocab: dict[str, int] = json.loads(vocab_path.read_text(encoding="utf-8"))
        merges: list[tuple[str, str]] = []
        for line in merges_path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#version"):
                continue
            first, second = line.split()
            merges.append((first, second))
        return cls(vocab, merges)

    def bpe(self, token: str) -> list[str]:
        word = [*token[:-1], token[-1] + "</w>"]
        while len(word) > 1:
            pairs = [(word[i], word[i + 1]) for i in range(len(word) - 1)]
            best = min(pairs, key=lambda p: self.ranks.get(p, sys.maxsize))
            if best not in self.ranks:
                break
            merged: list[str] = []
            i = 0
            while i < len(word):
                if i < len(word) - 1 and (word[i], word[i + 1]) == best:
                    merged.append(word[i] + word[i + 1])
                    i += 2
                else:
                    merged.append(word[i])
                    i += 1
            word = merged
        return word

    def encode(self, text: str) -> list[int]:
        """Token ids with BOS/EOS, truncated to CLIP's 77-token context (EOS kept)."""
        ids = [BOS_ID]
        for token in _TOKEN_RE.findall(clean_text(text)):
            mapped = "".join(self._byte_map[b] for b in token.encode("utf-8"))
            ids.extend(self.vocab[piece] for piece in self.bpe(mapped))
        ids = ids[: CONTEXT_LENGTH - 1]
        ids.append(EOS_ID)
        return ids


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def embed_texts(
    session: OnnxSession, tokenizer: ClipTokenizer, texts: list[str]
) -> list[np.ndarray]:
    """One L2-normalized text embedding per prompt (batch of 1, so no padding is needed)."""
    vectors: list[np.ndarray] = []
    for text in texts:
        ids = np.array([tokenizer.encode(text)], dtype=np.int64)
        (embeds, *_rest) = session.run(None, {"input_ids": ids})
        vec = l2_normalize(np.asarray(embeds)[0])
        if vec is None:
            raise ValueError(f"text encoder returned an unusable vector for {text!r}")
        vectors.append(vec)
    return vectors


def build_prompt_file(
    session: OnnxSession,
    tokenizer: ClipTokenizer,
    *,
    visual_sha256: list[str],
    text_sha256: str,
    prompts: dict[str, tuple[str, ...]] = PROMPTS_V1,
) -> dict[str, object]:
    pairs = [(label, text) for label, texts in prompts.items() for text in texts]
    vectors = embed_texts(session, tokenizer, [text for _, text in pairs])
    return {
        "model_id": CLIP_MODEL_ID,
        "label_set": LABEL_SET_V1,
        "visual_sha256": visual_sha256,
        "text_sha256": text_sha256,
        "dim": int(vectors[0].shape[0]),
        "prompts": [
            {"label": label, "text": text, "embedding_b64": encode_vector(vec)}
            for (label, text), vec in zip(pairs, vectors, strict=True)
        ],
    }


@app.command()
def main(
    models_dir: Annotated[Path, typer.Option(help="Directory with the fetched models.")] = (
        DEFAULT_MODELS_DIR
    ),
    visual: Annotated[
        list[str] | None,
        typer.Option(help="Visual model file(s) this text encoder pairs with (repeatable)."),
    ] = None,
    out: Annotated[Path, typer.Option(help="Output JSON file.")] = DEFAULT_PROMPT_FILE,
) -> None:
    models_dir = models_dir.resolve()
    visual_files = visual or ["clip_visual.onnx", "clip_visual_int8.onnx"]
    required = [models_dir / name for name in [*visual_files, "clip_text.onnx"]]
    required += [models_dir / "clip_vocab.json", models_dir / "clip_merges.txt"]
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        typer.echo(f"Missing: {', '.join(missing)}. Run scripts/fetch_models.py --text", err=True)
        sys.exit(2)

    session = get_session("clip_text.onnx", models_dir=models_dir)
    if session is None:
        sys.exit(2)
    tokenizer = ClipTokenizer.from_files(
        models_dir / "clip_vocab.json", models_dir / "clip_merges.txt"
    )
    payload = build_prompt_file(
        session,
        tokenizer,
        visual_sha256=[sha256_of(models_dir / name) for name in visual_files],
        text_sha256=sha256_of(models_dir / "clip_text.onnx"),
    )
    out.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    count = sum(len(texts) for texts in PROMPTS_V1.values())
    typer.echo(f"Wrote {count} prompt embeddings to {out}")


if __name__ == "__main__":
    app()

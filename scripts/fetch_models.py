"""Download the pinned CLIP ViT-B/32 ONNX weights into .models/ (developer setup step).

This is the only place in the project that touches the network. `phaicull scan` never
downloads anything; it reads whatever is already in `.models/`.

    uv run python scripts/fetch_models.py            # visual encoders (fp32 + int8)
    uv run python scripts/fetch_models.py --text     # also text encoder + tokenizer files
                                                     # (only needed to rebuild prompt embeddings)

Source: Hugging Face `Xenova/clip-vit-base-patch32` (MIT, ONNX export of
`openai/clip-vit-base-patch32`) at a pinned revision. Every file is checked against a pinned
size and SHA-256 before it is moved into place; a mismatch leaves no file behind.

Exit code: 0 all files present and verified, 1 a download or checksum failed.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer

from core.config import DEFAULT_MODELS_DIR

HF_REPO = "Xenova/clip-vit-base-patch32"
HF_REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"
HF_BASE_URL = f"https://huggingface.co/{HF_REPO}/resolve/{HF_REVISION}"
CHUNK = 1 << 20


@dataclass(frozen=True)
class ModelFile:
    remote: str
    local: str
    size: int
    sha256: str
    text_only: bool = False


FILES: tuple[ModelFile, ...] = (
    ModelFile(
        "onnx/vision_model.onnx",
        "clip_visual.onnx",
        351685709,
        "fd6e1402a588279d1723c7534d4bcba5bc0b14b47dfab0e46f8c47b8270d7d40",
    ),
    ModelFile(
        "onnx/vision_model_int8.onnx",
        "clip_visual_int8.onnx",
        88648877,
        "0ab0c1b3ace708e539633af1744d5a95247fe4e14d3e08ff197ef82a6cb9bd93",
    ),
    ModelFile(
        "onnx/text_model.onnx",
        "clip_text.onnx",
        254058553,
        "3f6571f5bad13a97c469c1622e1cfc4d9aef78b79fdbfcff804ca357bfada8cc",
        text_only=True,
    ),
    ModelFile(
        "vocab.json",
        "clip_vocab.json",
        862328,
        "5047b556ce86ccaf6aa22b3ffccfc52d391ea4accdab9c2f2407da5b742d4363",
        text_only=True,
    ),
    ModelFile(
        "merges.txt",
        "clip_merges.txt",
        524619,
        "9fd691f7c8039210e0fced15865466c65820d09b63988b0174bfe25de299051a",
        text_only=True,
    ),
)

app = typer.Typer(add_completion=False)


class ChecksumError(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def is_verified(path: Path, spec: ModelFile) -> bool:
    """True if `path` exists with the pinned size and SHA-256."""
    return path.is_file() and path.stat().st_size == spec.size and sha256_of(path) == spec.sha256


def download_verified(url: str, dest: Path, spec: ModelFile) -> None:
    """Stream `url` into `dest`, verifying size and SHA-256; never leaves a bad file behind."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    size = 0
    try:
        with urllib.request.urlopen(url) as resp, part.open("wb") as out:  # noqa: S310
            while chunk := resp.read(CHUNK):
                digest.update(chunk)
                size += len(chunk)
                out.write(chunk)
        if size != spec.size or digest.hexdigest() != spec.sha256:
            raise ChecksumError(
                f"{spec.remote}: got {size} bytes sha256={digest.hexdigest()}, "
                f"expected {spec.size} bytes sha256={spec.sha256}"
            )
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)


def fetch(
    dest_dir: Path, *, include_text: bool, base_url: str = HF_BASE_URL, force: bool = False
) -> list[str]:
    """Fetch pinned files into `dest_dir`. Returns error messages (empty = success)."""
    errors: list[str] = []
    for spec in FILES:
        if spec.text_only and not include_text:
            continue
        dest = dest_dir / spec.local
        if not force and is_verified(dest, spec):
            typer.echo(f"ok       {dest}")
            continue
        typer.echo(f"download {spec.remote} ({spec.size / 1e6:.0f} MB) -> {dest}")
        try:
            download_verified(f"{base_url}/{spec.remote}", dest, spec)
        except (OSError, ChecksumError) as exc:
            errors.append(f"{spec.local}: {exc}")
            typer.echo(f"FAILED   {spec.local}: {exc}", err=True)
            continue
        typer.echo(f"ok       {dest}")
    return errors


@app.command()
def main(
    text: Annotated[
        bool, typer.Option("--text", help="Also fetch the text encoder and tokenizer files.")
    ] = False,
    dest: Annotated[Path, typer.Option(help="Target directory.")] = DEFAULT_MODELS_DIR,
    force: Annotated[bool, typer.Option(help="Re-download even if files verify.")] = False,
) -> None:
    errors = fetch(dest.resolve(), include_text=text, force=force)
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    app()

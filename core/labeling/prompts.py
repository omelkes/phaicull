"""Label set v1 prompt ensembles and the precomputed CLIP text-embedding file.

Text embeddings are built once at development time (`scripts/build_prompt_embeddings.py`) and
committed, so no text encoder runs at scan time. The file is stamped with the model id, the
SHA-256 of every visual ONNX it is valid for, and the label set; a file that does not match the
loaded visual model must not be used.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, ValidationError

LABEL_SET_V1 = "v1"
LABELS_V1: tuple[str, ...] = ("people", "screenshot", "document", "nature", "other")
CLIP_MODEL_ID = "openai/clip-vit-base-patch32"
DEFAULT_PROMPT_FILE = Path(__file__).resolve().parent / "clip_vit_b32_prompts_v1.json"

PROMPTS_V1: dict[str, tuple[str, ...]] = {
    "people": (
        "a photo of a person",
        "a photo of people",
        "a photo of a child",
        "a photo of a baby",
        "a photo of kids playing",
        "a family photo",
        "a selfie",
        "a photo of a person seen from behind",
        "a photo of a small child far away",
        "a group photo of friends",
    ),
    "screenshot": (
        "a screenshot of a phone app",
        "a screenshot of a chat conversation",
        "a screenshot of a website",
        "a screenshot of a map",
        "a screenshot of a computer screen",
        "a meme",
    ),
    "document": (
        "a photo of a receipt",
        "a photo of a document",
        "a photo of a shopping list",
        "a photo of a handwritten note",
        "a photo of a whiteboard",
        "a photo of a printed page with text",
        "a photo of a product label",
    ),
    "nature": (
        "a landscape photo",
        "a photo of a sunset",
        "a photo of a forest",
        "a photo of flowers",
        "a photo of a garden",
        "a photo of the sky",
        "a photo of an animal",
        "a photo of a cat",
        "a photo of a dog",
    ),
    "other": (
        "a photo of a car",
        "a photo of food",
        "a photo of an object",
        "a photo of a parking lot",
        "a photo of a building",
        "a photo of a room interior",
    ),
}


class PromptFileError(ValueError):
    """The prompt-embedding file is missing, malformed, or built for another model."""


class _PromptEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    text: str = Field(min_length=1)
    embedding_b64: str


class PromptFile(BaseModel):
    """On-disk JSON schema (float32 little-endian vectors, base64)."""

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1)
    label_set: str
    visual_sha256: list[str] = Field(min_length=1)
    text_sha256: str
    dim: int = Field(gt=0)
    prompts: list[_PromptEntry] = Field(min_length=1)


@dataclass(frozen=True)
class PromptEmbeddings:
    model_id: str
    label_set: str
    visual_sha256: tuple[str, ...]
    labels: tuple[str, ...]
    texts: tuple[str, ...]
    vectors: np.ndarray

    def matches_visual(self, sha256: str) -> bool:
        return sha256 in self.visual_sha256

    def label_centroids(self) -> dict[str, np.ndarray]:
        """Unit-length mean of each label's prompt vectors (standard CLIP prompt ensemble)."""
        centroids: dict[str, np.ndarray] = {}
        for label in LABELS_V1:
            rows = self.vectors[[i for i, lab in enumerate(self.labels) if lab == label]]
            mean = rows.mean(axis=0)
            centroids[label] = (mean / np.linalg.norm(mean)).astype(np.float32)
        return centroids


def encode_vector(vector: np.ndarray) -> str:
    return base64.b64encode(np.asarray(vector, dtype="<f4").tobytes()).decode("ascii")


def load_prompt_embeddings(path: Path = DEFAULT_PROMPT_FILE) -> PromptEmbeddings:
    """Load and validate a prompt-embedding file for label set v1.

    Raises:
        PromptFileError: unreadable, schema-invalid, wrong label set, a label without prompts,
            or a vector that is not finite unit-length float32 of size ``dim``.
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        data = PromptFile.model_validate(raw)
    except (OSError, ValueError, ValidationError) as exc:
        raise PromptFileError(f"cannot read prompt file {path}: {exc}") from exc

    if data.label_set != LABEL_SET_V1:
        raise PromptFileError(f"label_set {data.label_set!r} != {LABEL_SET_V1!r}")
    labels = tuple(p.label for p in data.prompts)
    unknown = set(labels) - set(LABELS_V1)
    missing = set(LABELS_V1) - set(labels)
    if unknown or missing:
        raise PromptFileError(f"labels unknown={sorted(unknown)} missing={sorted(missing)}")

    vectors = np.empty((len(data.prompts), data.dim), dtype=np.float32)
    for i, entry in enumerate(data.prompts):
        try:
            buf = base64.b64decode(entry.embedding_b64, validate=True)
        except ValueError as exc:
            raise PromptFileError(f"prompt {entry.text!r}: bad base64") from exc
        if len(buf) != data.dim * 4:
            raise PromptFileError(f"prompt {entry.text!r}: {len(buf)} bytes, expected dim*4")
        vec = np.frombuffer(buf, dtype="<f4")
        norm = float(np.linalg.norm(vec))
        if not np.all(np.isfinite(vec)) or abs(norm - 1.0) > 1e-3:
            raise PromptFileError(f"prompt {entry.text!r}: not a finite unit vector")
        vectors[i] = vec

    return PromptEmbeddings(
        model_id=data.model_id,
        label_set=data.label_set,
        visual_sha256=tuple(data.visual_sha256),
        labels=labels,
        texts=tuple(p.text for p in data.prompts),
        vectors=vectors,
    )

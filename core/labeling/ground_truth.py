"""Ground-truth photo labels (`<folder>/phaicull/labels.json`) shared by labeling & eval scripts.

One multi-label file per photo folder supports every sprint:
- **Content (what):** ``people``, ``screenshot``, ``document``, ``nature``, ``animal``, ``other``
- **Who (identity):** ``family`` (implies ``people``; separates family/children from friends)
- **Technical:** ``excellent`` or ``iffy`` (none = technically fine), plus defects ``blurry``
  (the subject, not a soft background), ``noisy`` (sensor noise, dots/blocks/artifacts),
  ``dark``, ``overexposed``, ``bad_framing`` (subject cut off, tilted, lost in the frame)
- **Moment:** ``happy``, ``lovely``, ``great_moment``, ``eyes_closed``, ``awkward`` (odd
  expression or pose), ``bad_moment``
- **Verdict:** ``good`` or ``bad`` (would you keep it); no verdict = an ordinary photo
- **Source:** ``ai_made`` (generated or reworked with AI); none = a real camera photo

Technical and Moment tags may disagree (a blurry photo with a lovely moment can be ``good``).
Labeling guide: ``docs/labeling_guide.md``.

Keys of ``photos`` are POSIX paths relative to the labeled folder. A photo with ``[]`` was
reviewed and none of the tags apply (maps to ``"other"`` in Sprint 2); a photo missing from
``photos`` has not been reviewed yet.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.database.schema import PROJECT_PHAICULL_SUBDIR
from core.scanner.walker import discover_files

CONTENT_LABELS: tuple[str, ...] = (
    "people",
    "screenshot",
    "document",
    "nature",
    "animal",
    "other",
)
WHO_LABELS: tuple[str, ...] = ("family",)
DEFECT_LABELS: tuple[str, ...] = ("blurry", "noisy", "dark", "overexposed", "bad_framing")
TECHNICAL_LABELS: tuple[str, ...] = ("excellent", "iffy", *DEFECT_LABELS)
MOMENT_LABELS: tuple[str, ...] = (
    "happy",
    "lovely",
    "great_moment",
    "eyes_closed",
    "awkward",
    "bad_moment",
)
VERDICT_LABELS: tuple[str, ...] = ("good", "bad")
SOURCE_LABELS: tuple[str, ...] = ("ai_made",)
LABEL_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Content", CONTENT_LABELS),
    ("Who", WHO_LABELS),
    ("Technical", TECHNICAL_LABELS),
    ("Moment", MOMENT_LABELS),
    ("Verdict", VERDICT_LABELS),
    ("Source", SOURCE_LABELS),
)
LABELS: tuple[str, ...] = tuple(label for _, group in LABEL_GROUPS for label in group)
# Pairs that contradict each other; the labeler clears the other tag when one is checked.
CONFLICTING_LABELS: tuple[tuple[str, str], ...] = (
    ("good", "bad"),
    ("excellent", "iffy"),
    *(("excellent", defect) for defect in DEFECT_LABELS),
)
LABEL_FILENAME = "labels.json"


class LabelFile(BaseModel):
    """Hand labels for one folder, stored at ``<folder>/phaicull/labels.json``."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    label_set: list[str] = Field(default_factory=lambda: list(LABELS))
    photos: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _labels_in_set(self) -> LabelFile:
        allowed = set(self.label_set)
        for key, labels in self.photos.items():
            unknown = set(labels) - allowed
            if unknown:
                raise ValueError(f"{key}: unknown labels {sorted(unknown)}")
        return self

    def labels_for(self, key: str) -> list[str] | None:
        """Labels of a reviewed photo, or ``None`` when it has not been reviewed yet."""
        return self.photos.get(key)

    def set_labels(self, key: str, labels: set[str]) -> None:
        """Record ``labels`` for ``key`` in ``label_set`` order (``family`` implies ``people``)."""
        effective = set(labels)
        if "family" in effective and "people" in self.label_set:
            effective.add("people")
        self.photos[key] = [label for label in self.label_set if label in effective]


def sprint2_label_for(labels: Iterable[str]) -> str:
    """Derive Sprint 2's single v1 primary label from a reviewed photo's ground-truth tags.

    Precedence (docs/plan/sprint2-filtering-labeling.md):
    ``screenshot`` > ``people`` (including ``family``) > ``document`` >
    ``nature`` (including ``animal``) > ``other``.
    """
    tags = set(labels)
    if "screenshot" in tags:
        return "screenshot"
    if "people" in tags or "family" in tags:
        return "people"
    if "document" in tags:
        return "document"
    if "nature" in tags or "animal" in tags:
        return "nature"
    return "other"


def label_file_path(folder: Path) -> Path:
    """Default path for a folder's ground-truth labels (inside its ``phaicull/`` dir)."""
    return folder.resolve() / PROJECT_PHAICULL_SUBDIR / LABEL_FILENAME


def load_label_file(path: Path) -> LabelFile:
    """Read a label file; a missing file returns an empty ``LabelFile``.

    A file written with an older subset of ``LABELS`` gains the newer tags, so they show up
    in the labeler; its existing photo tags are unchanged.
    """
    if not path.exists():
        return LabelFile()
    data = LabelFile.model_validate_json(path.read_text(encoding="utf-8"))
    if set(data.label_set) < set(LABELS):
        data.label_set = list(LABELS)
    return data


def save_label_file(data: LabelFile, path: Path) -> None:
    """Write atomically (temp file + rename) so a crash never leaves half a file."""
    ordered = data.model_copy(update={"photos": dict(sorted(data.photos.items()))})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(ordered.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def photo_key(path: Path, folder: Path) -> str:
    """POSIX path of ``path`` relative to ``folder``."""
    return path.resolve().relative_to(folder.resolve()).as_posix()


def list_photos(folder: Path) -> list[Path]:
    """Supported images under ``folder`` (magic bytes, skips ``phaicull/``), sorted."""
    if not folder.is_dir():
        return []
    return discover_files(folder).valid


def next_unlabeled(keys: list[str], data: LabelFile, start: int) -> int | None:
    """Index of the first not-yet-reviewed key at or after ``start`` (wraps around)."""
    for offset in range(len(keys)):
        index = (start + offset) % len(keys)
        if data.labels_for(keys[index]) is None:
            return index
    return None

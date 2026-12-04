"""Tests for scripts/label_photos.py and core.labeling.ground_truth."""

from __future__ import annotations

import importlib.util
import json
import sys
import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from PIL import Image
from pydantic import ValidationError

from core.config import LoaderConfig

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "label_photos.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("label_photos", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lp = _load()


def _jpeg(path: Path, size: tuple[int, int] = (40, 30)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (120, 80, 40)).save(path, "JPEG")
    return path


# --- Label taxonomy & Sprint 2 derivation ---


def test_label_groups_cover_all_labels() -> None:
    grouped = tuple(label for _, group in lp.LABEL_GROUPS for label in group)
    assert grouped == lp.LABELS
    assert lp.CONTENT_LABELS == ("people", "screenshot", "document", "nature", "animal", "other")
    assert lp.WHO_LABELS == ("family",)
    assert lp.TECHNICAL_LABELS == (
        "excellent",
        "iffy",
        "blurry",
        "noisy",
        "dark",
        "overexposed",
        "bad_framing",
    )
    assert lp.MOMENT_LABELS == (
        "happy",
        "lovely",
        "great_moment",
        "eyes_closed",
        "awkward",
        "bad_moment",
    )
    assert lp.VERDICT_LABELS == ("good", "bad")
    assert lp.SOURCE_LABELS == ("ai_made",)
    rowed = {name for row in lp.GROUP_ROWS for name in row}
    assert rowed == {name for name, _ in lp.LABEL_GROUPS} - {"Content", "Who"}


def test_conflicting_labels_are_known_distinct_pairs() -> None:
    for a, b in lp.CONFLICTING_LABELS:
        assert a in lp.LABELS and b in lp.LABELS and a != b
    assert len(set(lp.CONFLICTING_LABELS)) == len(lp.CONFLICTING_LABELS)


def test_shortcuts_are_unique_letters_inside_each_label() -> None:
    assert set(lp.SHORTCUTS) == set(lp.LABELS)
    keys = list(lp.SHORTCUTS.values()) + list(lp.NAV_KEYS)
    assert len(keys) == len(set(keys))
    for label, key in lp.SHORTCUTS.items():
        assert len(key) == 1 and key.isalpha() and key.islower()
        assert key in label or lp.checkbox_text(label, key) == f"{label} ({key.upper()})"
    assert lp.checkbox_text("blurry", "b") == "blurry"  # underlined instead
    assert lp.checkbox_text("blurry", None) == "blurry"


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["screenshot", "people", "family"], "screenshot"),
        (["people", "nature", "blurry"], "people"),
        (["family", "good"], "people"),
        (["document", "dark"], "document"),
        (["nature", "good"], "nature"),
        (["animal", "eyes_closed"], "nature"),
        (["people", "awkward"], "people"),
        (["family", "blurry", "lovely", "good"], "people"),
        (["bad_moment", "bad"], "other"),
        (["people", "family", "ai_made"], "people"),
        (["people", "animal"], "people"),
        (["other"], "other"),
        (["blurry", "overexposed"], "other"),
        ([], "other"),
    ],
)
def test_sprint2_label_for_precedence(tags: list[str], expected: str) -> None:
    assert lp.sprint2_label_for(tags) == expected


# --- Label file ---


def test_missing_label_file_is_empty(tmp_path: Path) -> None:
    data = lp.load_label_file(tmp_path / "none.json")
    assert data.photos == {}
    assert data.label_set == list(lp.LABELS)


def test_save_and_load_roundtrip_and_family_implies_people(tmp_path: Path) -> None:
    out = tmp_path / "labels.json"
    data = lp.LabelFile()
    data.set_labels("b.jpg", {"good", "animal"})
    data.set_labels("a/x.jpg", {"family", "blurry"})  # family automatically adds people
    data.set_labels("c.jpg", set())
    lp.save_label_file(data, out)

    raw = json.loads(out.read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert list(raw["photos"]) == ["a/x.jpg", "b.jpg", "c.jpg"]
    assert raw["photos"]["a/x.jpg"] == ["people", "family", "blurry"]  # label_set order
    assert raw["photos"]["b.jpg"] == ["animal", "good"]
    assert not (tmp_path / "labels.json.tmp").exists()

    loaded = lp.load_label_file(out)
    assert loaded.labels_for("c.jpg") == []
    assert loaded.labels_for("missing.jpg") is None


def test_older_label_set_gains_new_tags_on_load(tmp_path: Path) -> None:
    out = tmp_path / "labels.json"
    out.write_text(
        '{"version": 1, "label_set": ["people", "blurry"], "photos": {"a.jpg": ["blurry"]}}',
        encoding="utf-8",
    )
    data = lp.load_label_file(out)
    assert data.label_set == list(lp.LABELS)
    assert data.labels_for("a.jpg") == ["blurry"]


def test_unknown_label_rejected(tmp_path: Path) -> None:
    out = tmp_path / "labels.json"
    out.write_text('{"version": 1, "photos": {"a.jpg": ["spaceship"]}}', encoding="utf-8")
    with pytest.raises(ValidationError):
        lp.load_label_file(out)


def test_corrupted_label_file_rejected(tmp_path: Path) -> None:
    out = tmp_path / "labels.json"
    out.write_text('{"version": 1, "photos": {', encoding="utf-8")
    with pytest.raises(ValidationError):
        lp.load_label_file(out)


def test_label_file_lives_in_phaicull_dir_and_is_not_scanned(tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    photo = _jpeg(folder / "a.jpg")
    out = lp.label_file_path(folder)
    assert out == folder.resolve() / "phaicull" / "labels.json"

    data = lp.LabelFile()
    data.set_labels("a.jpg", {"good"})
    lp.save_label_file(data, out)  # creates phaicull/
    assert lp.load_label_file(out).labels_for("a.jpg") == ["good"]
    assert lp.list_photos(folder) == [photo.resolve()]


def test_next_unlabeled_wraps() -> None:
    data = lp.LabelFile()
    keys = ["a", "b", "c"]
    data.set_labels("b", set())
    assert lp.next_unlabeled(keys, data, 1) == 2
    data.set_labels("c", {"dark"})
    assert lp.next_unlabeled(keys, data, 1) == 0
    data.set_labels("a", set())
    assert lp.next_unlabeled(keys, data, 0) is None


# --- Photos ---


def test_list_photos_uses_magic_bytes_and_skips_phaicull(tmp_path: Path) -> None:
    good = _jpeg(tmp_path / "sub" / "a.jpg")
    _jpeg(tmp_path / "phaicull" / "thumbs" / "t.jpg")
    (tmp_path / "notes.jpg").write_text("not an image", encoding="utf-8")
    (tmp_path / "empty.png").write_bytes(b"")

    photos = lp.list_photos(tmp_path)
    assert photos == [good.resolve()]
    assert lp.photo_key(photos[0], tmp_path) == "sub/a.jpg"
    assert lp.list_photos(tmp_path / "does_not_exist") == []


def test_preview_happy_path_and_extreme_aspect(tmp_path: Path) -> None:
    loader = LoaderConfig()
    normal = lp.load_preview(_jpeg(tmp_path / "a.jpg"), loader)
    assert isinstance(normal, Image.Image) and normal.size == (40, 30)

    wide = lp.load_preview(_jpeg(tmp_path / "wide.jpg", (5000, 2)), loader)
    assert isinstance(wide, Image.Image) and max(wide.size) == lp.PREVIEW_MAX

    pixel = lp.load_preview(_jpeg(tmp_path / "one.jpg", (1, 1)), loader)
    assert isinstance(pixel, Image.Image) and pixel.size == (1, 1)


def test_preview_failure_returns_reason(tmp_path: Path) -> None:
    loader = LoaderConfig()
    empty = tmp_path / "empty.jpg"
    empty.write_bytes(b"")
    assert lp.load_preview(empty, loader) == "zero_byte"

    truncated = tmp_path / "cut.jpg"
    truncated.write_bytes(_jpeg(tmp_path / "full.jpg").read_bytes()[:50])
    assert isinstance(lp.load_preview(truncated, loader), str)

    text = tmp_path / "notes.txt"
    text.write_text("hello", encoding="utf-8")
    assert lp.load_preview(text, loader) == "cannot_open"


def test_exclude_photo_moves_into_phaicull_and_never_overwrites(tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    first = _jpeg(folder / "sub" / "a.jpg")
    moved = lp.exclude_photo(first, folder)
    assert moved == folder.resolve() / "phaicull" / "excluded" / "sub" / "a.jpg"
    assert moved.is_file() and not first.exists()

    second = _jpeg(folder / "sub" / "a.jpg", (10, 10))
    moved_again = lp.exclude_photo(second, folder)
    assert moved_again.name == "a_1.jpg"
    assert moved.is_file() and moved_again.is_file()
    assert lp.list_photos(folder) == []  # the scanner and labeler skip phaicull/


# --- Window (needs a display; skipped on headless CI) ---


@pytest.fixture
def tk_root() -> Iterator[tk.Tk]:
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    yield root
    root.destroy()


def _widgets(widget: tk.Misc) -> Iterator[tk.Misc]:
    for child in widget.winfo_children():
        yield child
        yield from _widgets(child)


def test_tall_photo_keeps_controls_visible_and_text_is_ascii(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    folder = tmp_path / "photos"
    _jpeg(folder / "tall.jpg", (300, 6000))
    app = lp.LabelerApp(tk_root, folder, lp.label_file_path(folder), lp.list_photos(folder))
    tk_root.geometry("800x600")
    for _ in range(30):  # several <Configure> -> redraw rounds
        tk_root.update()

    controls = [w for w in _widgets(tk_root) if isinstance(w, tk.Checkbutton | tk.Button)]
    assert {str(w.cget("text")) for w in controls} >= {
        "< Back",
        "Done >",
        "noisy",
        "bad_framing (V)",
        "ai_made (Z)",
    }
    for widget in controls:
        assert str(widget.cget("text")).isascii()
        assert widget.winfo_ismapped()
        assert widget.winfo_height() >= widget.winfo_reqheight()  # not squeezed by the photo
        bottom = widget.winfo_rooty() + widget.winfo_height()
        assert bottom <= tk_root.winfo_rooty() + tk_root.winfo_height()

    app.toggle("noisy")
    assert lp.load_label_file(app.out).labels_for("tall.jpg") == ["noisy"]


def test_verdict_is_good_or_bad_never_both(tk_root: tk.Tk, tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    _jpeg(folder / "a.jpg")
    app = lp.LabelerApp(tk_root, folder, lp.label_file_path(folder), lp.list_photos(folder))

    app.toggle("blurry")
    app.toggle("lovely")
    app.toggle("good")
    assert lp.load_label_file(app.out).labels_for("a.jpg") == ["blurry", "lovely", "good"]
    app.toggle("bad")
    assert lp.load_label_file(app.out).labels_for("a.jpg") == ["blurry", "lovely", "bad"]
    app.toggle("bad")
    assert lp.load_label_file(app.out).labels_for("a.jpg") == ["blurry", "lovely"]


def test_excellent_clears_iffy_and_defects_and_back(tk_root: tk.Tk, tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    _jpeg(folder / "a.jpg")
    app = lp.LabelerApp(tk_root, folder, lp.label_file_path(folder), lp.list_photos(folder))

    for label in ("iffy", "noisy", "dark", "bad_framing", "happy"):
        app.toggle(label)
    app.toggle("excellent")
    assert lp.load_label_file(app.out).labels_for("a.jpg") == ["excellent", "happy"]
    app.toggle("blurry")
    assert lp.load_label_file(app.out).labels_for("a.jpg") == ["blurry", "happy"]
    app.toggle("iffy")  # iffy may sit next to a defect
    assert lp.load_label_file(app.out).labels_for("a.jpg") == ["iffy", "blurry", "happy"]


def test_exclude_moves_photo_drops_labels_and_shows_next(tk_root: tk.Tk, tmp_path: Path) -> None:
    folder = tmp_path / "photos"
    for name in ("a.jpg", "b.jpg"):
        _jpeg(folder / name)
    app = lp.LabelerApp(tk_root, folder, lp.label_file_path(folder), lp.list_photos(folder))
    app.toggle("people")
    assert app.key == "a.jpg"

    app.exclude()
    assert app.keys == ["b.jpg"] and app.key == "b.jpg"
    assert lp.load_label_file(app.out).labels_for("a.jpg") is None
    assert (folder / "phaicull" / "excluded" / "a.jpg").is_file()
    assert [p.name for p in lp.list_photos(folder)] == ["b.jpg"]

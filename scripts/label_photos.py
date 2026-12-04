"""Hand-label photos for tests: a small offline Tkinter window that writes a JSON file.

    uv run python scripts/label_photos.py .local-photos/labeling-pilot
    uv run python scripts/label_photos.py .local-photos/benchmark --out my-labels.json

Label groups (any combination per photo); the shortcut letter is underlined in the window:
- Content:   [p]eople, [s]creenshot, [d]ocument, [n]ature, ani[m]al, [o]ther
- Who:       [f]amily (automatically includes people)
- Technical: e[x]cellent or iff[y] (one at most; none = fine), then [b]lurry (the subject,
             not a soft background), no[i]sy, dar[k], ov[e]rexposed, bad_framing (V)
- Moment:    [h]appy, [l]ovely, g[r]eat_moment, eyes_[c]losed, a[w]kward, bad_momen[t]
- Verdict:   [g]ood or b[a]d (one at most; none = ordinary)
- Source:    ai_made (Z) (generated or reworked with AI; none = real camera photo)
Contradicting tags (CONFLICTING_LABELS) clear each other. Guide: docs/labeling_guide.md.

Navigation: Right/Space/Enter = done and next, Left = back, U = next unlabeled, Esc/Q = quit.
Delete/BackSpace = exclude the photo from the dataset: it moves to
`<folder>/phaicull/excluded/` (never deleted, the scanner skips it) and its labels are dropped.
Letters work with Caps Lock on. Every change is saved at once.

Default output is `<folder>/phaicull/labels.json` (`label_file_path(folder)`),
next to `phaicull.db`, so tests find it from the folder alone and the scanner
never sees it. File format (version 1):

    {
      "version": 1,
      "label_set": [
        "people", "screenshot", "document", "nature", "animal", "other",
        "family",
        "excellent", "iffy", "blurry", "noisy", "dark", "overexposed", "bad_framing",
        "happy", "lovely", "great_moment", "eyes_closed", "awkward", "bad_moment",
        "good", "bad",
        "ai_made"
      ],
      "photos": {"sub/IMG_0001.jpg": ["people", "family", "good"], "IMG_0002.jpg": []}
    }

Keys of `photos` are POSIX paths relative to the labeled folder. A photo with
`[]` was reviewed and none of the labels apply; a photo missing from `photos`
was not reviewed yet. Fully offline; writes only the label file.
"""

from __future__ import annotations

import shutil
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer
from loguru import logger
from PIL import Image, ImageTk

from core.config import LoaderConfig
from core.database.schema import PROJECT_PHAICULL_SUBDIR
from core.labeling.ground_truth import (
    CONFLICTING_LABELS,
    CONTENT_LABELS,
    LABEL_FILENAME,
    LABEL_GROUPS,
    LABELS,
    MOMENT_LABELS,
    SOURCE_LABELS,
    TECHNICAL_LABELS,
    VERDICT_LABELS,
    WHO_LABELS,
    LabelFile,
    label_file_path,
    list_photos,
    load_label_file,
    next_unlabeled,
    photo_key,
    save_label_file,
    sprint2_label_for,
)
from core.loader.image_loader import try_load_image

# Letters, not digits: the digit row types other characters on some layouts (e.g. Czech).
# A letter inside the label is underlined; any other letter is shown as "label (K)".
SHORTCUTS: dict[str, str] = {
    "people": "p",
    "screenshot": "s",
    "document": "d",
    "nature": "n",
    "animal": "m",
    "other": "o",
    "family": "f",
    "excellent": "x",
    "iffy": "y",
    "blurry": "b",
    "noisy": "i",
    "dark": "k",
    "overexposed": "e",
    "bad_framing": "v",
    "happy": "h",
    "lovely": "l",
    "great_moment": "r",
    "eyes_closed": "c",
    "awkward": "w",
    "bad_moment": "t",
    "good": "g",
    "bad": "a",
    "ai_made": "z",
}
NAV_KEYS = ("u", "q")
PREVIEW_MAX = 2048  # decoded photos are shrunk to this before display
EXCLUDED_SUBDIR = "excluded"
# Content/Who share the first row with the buttons; the rest get a row per entry, top to bottom.
GROUP_ROWS: tuple[tuple[str, ...], ...] = (("Technical", "Verdict"), ("Moment", "Source"))

__all__ = [
    "CONFLICTING_LABELS",
    "CONTENT_LABELS",
    "EXCLUDED_SUBDIR",
    "GROUP_ROWS",
    "MOMENT_LABELS",
    "NAV_KEYS",
    "SOURCE_LABELS",
    "SHORTCUTS",
    "LABEL_FILENAME",
    "LABEL_GROUPS",
    "LABELS",
    "PREVIEW_MAX",
    "TECHNICAL_LABELS",
    "VERDICT_LABELS",
    "WHO_LABELS",
    "LabelFile",
    "LabelerApp",
    "checkbox_text",
    "exclude_photo",
    "label_file_path",
    "list_photos",
    "load_label_file",
    "load_preview",
    "next_unlabeled",
    "photo_key",
    "save_label_file",
    "sprint2_label_for",
]

app = typer.Typer(add_completion=False)


def load_preview(path: Path, loader: LoaderConfig) -> Image.Image | str:
    """Decoded, auto-oriented RGB preview, or the failure reason as text."""
    result = try_load_image(
        path,
        max_file_size_bytes=loader.max_file_size_bytes,
        max_dimension=loader.max_image_dimension,
    )
    if result.image is None:
        return result.failure.value if result.failure else "unknown"
    preview = Image.fromarray(result.image[:, :, ::-1])
    preview.thumbnail((PREVIEW_MAX, PREVIEW_MAX))
    return preview


def checkbox_text(label: str, key_char: str | None) -> str:
    """Checkbox caption: the label, plus ``(K)`` when its shortcut is not a letter in it."""
    if key_char is None or key_char in label:
        return label
    return f"{label} ({key_char.upper()})"


def exclude_photo(path: Path, folder: Path) -> Path:
    """Move ``path`` to ``<folder>/phaicull/excluded/`` (same relative path); never overwrites."""
    key = photo_key(path, folder)
    target = folder.resolve() / PROJECT_PHAICULL_SUBDIR / EXCLUDED_SUBDIR / key
    stem, suffix = target.stem, target.suffix
    n = 1
    while target.exists():
        target = target.with_name(f"{stem}_{n}{suffix}")
        n += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(path, target)
    return target


# --- Window ---


class LabelerApp:
    def __init__(self, root: tk.Tk, folder: Path, out: Path, photos: list[Path]) -> None:
        self.root = root
        self.folder = folder
        self.out = out
        self.photos = photos
        self.keys = [photo_key(p, folder) for p in photos]
        self.data = load_label_file(out)
        self.loader = LoaderConfig()
        self.index = next_unlabeled(self.keys, self.data, 0) or 0
        self.preview: Image.Image | str = ""
        self.tk_image: ImageTk.PhotoImage | None = None
        self.vars = {label: tk.BooleanVar() for label in self.data.label_set}
        self.drawn_size: tuple[int, int] | None = None
        shortcuts = {label: key for label, key in SHORTCUTS.items() if label in self.vars}

        root.title(f"Phaicull labeler - {folder.name}")
        width = min(1200, root.winfo_screenwidth() - 40)
        height = min(900, root.winfo_screenheight() - 100)
        root.geometry(f"{width}x{height}")
        root.configure(bg="#222")

        self.status = tk.Label(root, anchor="w", bg="#222", fg="#ddd", font=("TkDefaultFont", 11))
        self.status.pack(side="top", fill="x", padx=8, pady=(6, 0))

        # Controls are packed (from the bottom) before the photo, so pack gives them their
        # space first and a tall photo can only shrink, never push them out of the window.
        tk.Label(
            root,
            text="Underlined letter = toggle tag  |  Right / Space / Enter = done, next  |  "
            "Left = back  |  U = next unlabeled  |  Delete = exclude  |  Q / Esc = quit",
            anchor="w",
            bg="#222",
            fg="#999",
            font=("TkDefaultFont", 10),
        ).pack(side="bottom", fill="x", padx=8, pady=(0, 6))
        group_row: dict[str, tk.Frame] = {}
        for names in reversed(GROUP_ROWS):
            frame = tk.Frame(root, bg="#222")
            frame.pack(side="bottom", fill="x", padx=8, pady=(0, 2))
            group_row.update(dict.fromkeys(names, frame))
        row1 = tk.Frame(root, bg="#222")
        row1.pack(side="bottom", fill="x", padx=8, pady=(0, 2))

        # No border/padding: otherwise the label asks for a few px more than the photo it was
        # sized to, <Configure> grows the photo again, and the window creeps on every redraw.
        self.canvas = tk.Label(
            root,
            bg="#111",
            fg="#f66",
            font=("TkDefaultFont", 14),
            bd=0,
            highlightthickness=0,
            padx=0,
            pady=0,
        )
        self.canvas.pack(side="top", fill="both", expand=True, padx=8, pady=6)

        # ASCII only: Tk prints "\u25b6" when no installed font has a symbol.
        # takefocus=0: a focused widget would also react to Space/Enter, on top of "Done".
        tk.Button(row1, text="< Back", command=self.back, takefocus=0).pack(
            side="left", padx=(0, 8)
        )
        tk.Button(row1, text="Done >", command=self.done, takefocus=0).pack(
            side="right", padx=(8, 0)
        )

        placed: set[str] = set()
        for group_name, group_labels in LABEL_GROUPS:
            present = [lab for lab in group_labels if lab in self.vars]
            if not present:
                continue
            self._add_group(group_row.get(group_name, row1), group_name, present, shortcuts)
            placed.update(present)

        extras = [lab for lab in self.data.label_set if lab not in placed]
        if extras:
            self._add_group(row1, "Other", extras, shortcuts)

        for label, key_char in shortcuts.items():
            for char in (key_char, key_char.upper()):
                root.bind(char, self._toggle_handler(label))

        for key in ("<Right>", "<space>", "<Return>", "<KP_Enter>"):
            root.bind(key, lambda _e: self.done())
        root.bind("<Left>", lambda _e: self.back())
        for key in ("u", "U"):
            root.bind(key, lambda _e: self.jump_unlabeled())
        for key in ("<Delete>", "<BackSpace>"):
            root.bind(key, lambda _e: self.exclude())
        for key in ("<Escape>", "q", "Q"):
            root.bind(key, lambda _e: root.destroy())
        self.canvas.bind("<Configure>", lambda _e: self.draw())

        self.show()

    def _add_group(
        self,
        parent: tk.Frame,
        title: str,
        labels: list[str],
        shortcuts: dict[str, str],
    ) -> None:
        tk.Label(
            parent, text=f"{title}:", bg="#222", fg="#999", font=("TkDefaultFont", 10, "bold")
        ).pack(side="left", padx=(8, 2))
        for label in labels:
            key_char = shortcuts.get(label)
            tk.Checkbutton(
                parent,
                text=checkbox_text(label, key_char),
                underline=label.index(key_char) if key_char and key_char in label else -1,
                variable=self.vars[label],
                command=self._check_handler(label),
                font=("TkDefaultFont", 11),
                takefocus=0,
            ).pack(side="left", padx=4)

    def _toggle_handler(self, label: str) -> Callable[[tk.Event[tk.Misc]], None]:
        return lambda _event: self.toggle(label)

    def _check_handler(self, label: str) -> Callable[[], None]:
        return lambda: self.on_check(label)

    @property
    def key(self) -> str:
        return self.keys[self.index]

    def show(self) -> None:
        self.preview = load_preview(self.photos[self.index], self.loader)
        current = set(self.data.labels_for(self.key) or [])
        for label, var in self.vars.items():
            var.set(label in current)
        self.drawn_size = None
        self.draw()
        self.update_status()

    def draw(self) -> None:
        if isinstance(self.preview, str):
            self.tk_image = None
            self.canvas.configure(image="", text=f"Cannot load photo: {self.preview}")
            return
        width = max(self.canvas.winfo_width(), 100)
        height = max(self.canvas.winfo_height(), 100)
        if self.drawn_size == (width, height):
            return  # <Configure> fires again after every image swap; skip the redundant resize
        self.drawn_size = (width, height)
        fitted = self.preview.copy()
        fitted.thumbnail((width, height))
        self.tk_image = ImageTk.PhotoImage(fitted)
        self.canvas.configure(image=self.tk_image, text="")

    def update_status(self) -> None:
        reviewed = sum(1 for k in self.keys if self.data.labels_for(k) is not None)
        labels = self.data.labels_for(self.key)
        if labels is None:
            state = "not reviewed"
        else:
            s2 = sprint2_label_for(labels)
            state = f"{', '.join(labels) or 'none'}  (s2: {s2})"
        self.status.configure(
            text=f"{self.index + 1}/{len(self.keys)}  |  reviewed {reviewed}  |  "
            f"{self.key}  |  [{state}]"
        )

    def _sync_family_people(self, changed: str) -> None:
        """Keep `family` and `people` consistent: `family` implies `people`."""
        if changed == "family" and self.vars["family"].get() and "people" in self.vars:
            self.vars["people"].set(True)
        elif changed == "people" and not self.vars["people"].get() and "family" in self.vars:
            self.vars["family"].set(False)

    def _clear_conflicts(self, changed: str) -> None:
        """Checking a tag clears every tag that contradicts it."""
        if not self.vars[changed].get():
            return
        for a, b in CONFLICTING_LABELS:
            other = b if changed == a else a if changed == b else None
            if other is not None and other in self.vars:
                self.vars[other].set(False)

    def on_check(self, label: str) -> None:
        self._sync_family_people(label)
        self._clear_conflicts(label)
        self.store()

    def store(self) -> None:
        self.data.set_labels(self.key, {label for label, var in self.vars.items() if var.get()})
        save_label_file(self.data, self.out)
        self.update_status()

    def toggle(self, label: str) -> None:
        var = self.vars[label]
        var.set(not var.get())
        self.on_check(label)

    def done(self) -> None:
        self.store()
        if self.index < len(self.keys) - 1:
            self.index += 1
            self.show()

    def back(self) -> None:
        if self.index > 0:
            self.index -= 1
            self.show()

    def exclude(self) -> None:
        """Move the current photo out of the dataset and drop its labels."""
        key = self.key
        target = exclude_photo(self.photos[self.index], self.folder)
        self.data.photos.pop(key, None)
        save_label_file(self.data, self.out)
        del self.photos[self.index]
        del self.keys[self.index]
        typer.echo(f"Excluded {key} -> {target}")
        if not self.photos:
            self.root.destroy()
            return
        self.index = min(self.index, len(self.photos) - 1)
        self.show()

    def jump_unlabeled(self) -> None:
        index = next_unlabeled(self.keys, self.data, self.index + 1)
        if index is not None:
            self.index = index
            self.show()


@app.command()
def main(
    folder: Annotated[Path, typer.Argument(help="Folder with photos to label.")],
    out: Annotated[
        Path | None, typer.Option(help="Label file. Default: <folder>/phaicull/labels.json.")
    ] = None,
) -> None:
    """Open the labeling window for FOLDER."""
    logger.remove()
    logger.add(sys.stderr, level="WARNING")
    if not folder.is_dir():
        typer.echo(f"Not a folder: {folder}", err=True)
        raise typer.Exit(2)
    folder = folder.resolve()
    out = (out or label_file_path(folder)).resolve()
    if folder in out.parents and folder / PROJECT_PHAICULL_SUBDIR not in out.parents:
        typer.echo("Warning: label file is inside the folder; scans will see it.", err=True)
    photos = list_photos(folder)
    if not photos:
        typer.echo(f"No supported photos in {folder}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{len(photos)} photos → labels in {out}")
    root = tk.Tk()
    LabelerApp(root, folder, out, photos)
    root.mainloop()


if __name__ == "__main__":
    app()

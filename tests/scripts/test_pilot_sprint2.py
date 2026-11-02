"""Tests for scripts/pilot_sprint2.py (pure metrics, labels.json discovery, fake embeddings)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import cv2
import numpy as np

from core.labeling.ground_truth import LabelFile, label_file_path, save_label_file
from core.labeling.prompts import LABELS_V1

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pilot_sprint2.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("pilot_sprint2", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ps = _load()


def _centroids() -> dict[str, np.ndarray]:
    return {label: np.eye(len(LABELS_V1), dtype=np.float32)[i] for i, label in enumerate(LABELS_V1)}


def _run(embeddings: list[np.ndarray | None]) -> object:
    modes = ("center_crop", "pad")
    return ps.VariantRun(
        embeddings={m: list(embeddings) for m in modes},
        decode_ms=[10.0] * len(embeddings),
        embed_ms={m: [100.0] * sum(e is not None for e in embeddings) for m in modes},
        peak_rss_mb=400.0,
    )


# --- Sweep / metrics ---


def test_people_sweep_recall_and_precision() -> None:
    sweep = ps.people_sweep([0.9, 0.8, 0.7, 0.6], [True, False, True, False])
    assert [(p.threshold, p.recall, p.precision) for p in sweep] == [
        (0.9, 0.5, 1.0),
        (0.8, 0.5, 0.5),
        (0.7, 1.0, 2 / 3),
        (0.6, 1.0, 0.5),
    ]
    best = ps.best_recall_at_precision(sweep, 0.9)
    assert best is not None and best.threshold == 0.9
    at_goal = ps.precision_at_recall(sweep, 0.95)
    assert at_goal is not None and at_goal.threshold == 0.7


def test_unreachable_targets_return_none() -> None:
    sweep = ps.people_sweep([0.5, 0.9], [True, False])
    assert ps.best_recall_at_precision(sweep, 0.9) is None
    assert ps.precision_at_recall(ps.people_sweep([], []), 0.95) is None


def test_confusion_matrix_counts() -> None:
    matrix = ps.confusion_matrix(["people", "people", "nature"], ["people", "other", "nature"])
    assert matrix["people"]["people"] == 1 and matrix["people"]["other"] == 1
    assert matrix["nature"]["nature"] == 1
    assert set(matrix) == set(LABELS_V1)


# --- Scoring ---


def test_score_config_perfect_embeddings_pass_gate() -> None:
    centroids = _centroids()
    photos = [
        ps.PilotPhoto(Path(f"/p/{label}_{i}.jpg"), label, f"{label}_{i}.jpg")
        for label in LABELS_V1
        for i in range(2)
    ]
    run = _run([centroids[p.truth] for p in photos])
    result = ps.score_config("m.onnx", "pad", photos, run, centroids)
    assert result.embedded == 10 and result.failed == 0
    assert result.argmax_accuracy == 1.0
    for kind in ("absolute", "margin"):
        best = result.people[kind].best_at_precision
        assert best is not None and best.recall == 1.0
        assert result.people[kind].missed_people == []
    assert ps.gate_verdict([result]) == "PASS"


def test_score_config_counts_failed_decodes_and_misses() -> None:
    centroids = _centroids()
    photos = [
        ps.PilotPhoto(Path("/p/a.jpg"), "people", "a.jpg"),
        ps.PilotPhoto(Path("/p/b.jpg"), "people", "b.jpg"),
        ps.PilotPhoto(Path("/p/c.jpg"), "people", "c.jpg"),
        ps.PilotPhoto(Path("/p/d.jpg"), "nature", "d.jpg"),
    ]
    run = _run([centroids["people"], centroids["nature"], None, centroids["nature"]])
    result = ps.score_config("m.onnx", "center_crop", photos, run, centroids)
    assert result.embedded == 3 and result.failed == 1
    assert result.people["absolute"].missed_people == ["b.jpg"]
    assert ps.gate_verdict([result]) == "FAIL"


def test_gate_fails_with_no_results() -> None:
    assert ps.gate_verdict([]) == "FAIL"


# --- Discovery from labels.json ---


def test_discover_pilot_uses_labels_json_precedence_and_skips_unreviewed(tmp_path: Path) -> None:
    image = np.full((8, 8, 3), 100, dtype=np.uint8)
    for rel in ("b.png", "a.png", "sub/c.png", "unlabeled.png", "empty_tags.png"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(tmp_path / rel), image)
    (tmp_path / "notes.txt").write_text("not an image", encoding="utf-8")
    (tmp_path / "fake.jpg").write_bytes(b"")

    labels = LabelFile()
    labels.set_labels("a.png", {"family", "good"})  # -> people
    labels.set_labels("b.png", {"screenshot", "people"})  # precedence -> screenshot
    labels.set_labels("sub/c.png", {"animal", "blurry"})  # animal -> nature
    labels.set_labels("empty_tags.png", set())  # reviewed with [] -> other
    save_label_file(labels, label_file_path(tmp_path))

    photos = ps.discover_pilot(tmp_path)
    assert [(p.truth, p.name) for p in photos] == [
        ("people", "a.png"),
        ("screenshot", "b.png"),
        ("other", "empty_tags.png"),
        ("nature", "sub/c.png"),
    ]


def test_discover_pilot_missing_root_or_labels_file_is_empty(tmp_path: Path) -> None:
    assert ps.discover_pilot(tmp_path / "missing") == []
    image = np.full((8, 8, 3), 100, dtype=np.uint8)
    cv2.imwrite(str(tmp_path / "a.png"), image)
    assert ps.discover_pilot(tmp_path) == []

"""Sprint 2 pilot gate: CLIP zero-shot `people` recall on ~100 hand-labeled photos (S2.2).

Plan and gate rule: docs/plan/sprint2-filtering-labeling.md ("Pilot gate").

    uv run python scripts/fetch_models.py
    uv run python scripts/label_photos.py .local-photos/labeling-pilot
    uv run python scripts/pilot_sprint2.py                  # .local-photos/labeling-pilot/

Ground truth comes from `<pilot>/phaicull/labels.json` (written by `scripts/label_photos.py`),
mapped to Sprint 2's v1 labels (`people`, `screenshot`, `document`, `nature`, `other`) via
`sprint2_label_for` (`screenshot` > `people`/`family` > `document` > `nature`/`animal` > `other`).
Unreviewed photos in the folder are ignored. Every visual model variant (fp32, int8) runs in its
own fresh single-worker process (`spawn`), so peak RSS is what one scan worker uses on these
photos. Both framing modes (center crop, pad to square) are scored from the same decode.

For each variant x mode it reports `people` recall/precision over a threshold sweep on two
scores (`absolute`: people prompt-ensemble similarity, `margin`: people minus the best other
label), per-image latency, peak RSS per worker, the argmax confusion matrix (informational)
and the missed `people` photos.

Gate: PASS if some variant x mode x score reaches `people` recall >= 85% at precision >= 90%
(the sprint goal is 95%; the pilot is a go/no-go signal). FAIL means add the YuNet booster
or revise the goal before S2.3.

Exit code: 0 gate passed, 1 gate failed, 2 could not run (no labeled photos, models or prompts).
Fully offline; writes only the report file.
"""

from __future__ import annotations

import hashlib
import multiprocessing as mp
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import numpy as np
import typer
from pydantic import BaseModel

from core.config import DEFAULT_MODELS_DIR, LoaderConfig
from core.inference import get_session
from core.inference.clip import FrameMode, embed_image
from core.labeling.ground_truth import (
    label_file_path,
    list_photos,
    load_label_file,
    photo_key,
    sprint2_label_for,
)
from core.labeling.prompts import (
    DEFAULT_PROMPT_FILE,
    LABELS_V1,
    PromptFileError,
    load_prompt_embeddings,
)
from core.loader.image_loader import try_load_image

DEFAULT_PILOT = Path(".local-photos/labeling-pilot")
DEFAULT_VARIANTS = ("clip_visual.onnx", "clip_visual_int8.onnx")
PEOPLE = "people"
MIN_PEOPLE = 40
GATE_RECALL = 0.85
GOAL_RECALL = 0.95
GOAL_PRECISION = 0.90

app = typer.Typer(add_completion=False)


# --- Discovery ---


@dataclass(frozen=True)
class PilotPhoto:
    path: Path
    truth: str
    name: str


def discover_pilot(root: Path, label_file: Path | None = None) -> list[PilotPhoto]:
    """Reviewed supported images under `root` with their Sprint 2 v1 truth from labels.json."""
    root = root.resolve()
    labels_path = (label_file or label_file_path(root)).resolve()
    if not root.is_dir() or not labels_path.is_file():
        return []
    data = load_label_file(labels_path)
    photos: list[PilotPhoto] = []
    for path in list_photos(root):
        key = photo_key(path, root)
        raw_labels = data.labels_for(key)
        if raw_labels is None:
            continue
        photos.append(PilotPhoto(path, sprint2_label_for(raw_labels), key))
    return photos


# --- Brawn: one fresh process per model variant ---


@dataclass
class VariantRun:
    embeddings: dict[str, list[np.ndarray | None]]
    decode_ms: list[float]
    embed_ms: dict[str, list[float]]
    peak_rss_mb: float | None
    load_error: str | None = None


def peak_rss_mb() -> float | None:
    """Peak resident set size of this process in MB (None where `resource` is unavailable)."""
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def embed_variant(
    model_path: Path, paths: list[Path], max_file_size_bytes: int, max_dimension: int
) -> VariantRun:
    modes = list(FrameMode)
    run = VariantRun({m.value: [] for m in modes}, [], {m.value: [] for m in modes}, None)
    session = get_session(model_path)
    if session is None:
        run.load_error = f"cannot load {model_path}"
        return run
    for path in paths:
        started = time.perf_counter()
        image = try_load_image(
            path, max_file_size_bytes=max_file_size_bytes, max_dimension=max_dimension
        ).image
        run.decode_ms.append((time.perf_counter() - started) * 1000)
        for mode in modes:
            if image is None:
                run.embeddings[mode.value].append(None)
                continue
            started = time.perf_counter()
            run.embeddings[mode.value].append(embed_image(session, image, mode))
            run.embed_ms[mode.value].append((time.perf_counter() - started) * 1000)
    run.peak_rss_mb = peak_rss_mb()
    return run


# --- Metrics (pure) ---


class SweepPoint(BaseModel):
    threshold: float
    recall: float
    precision: float


def people_sweep(scores: list[float], is_people: list[bool]) -> list[SweepPoint]:
    """Recall/precision of `score >= t` for every distinct score t, highest t first."""
    positives = sum(is_people)
    points: list[SweepPoint] = []
    for threshold in sorted(set(scores), reverse=True):
        predicted = [s >= threshold for s in scores]
        tp = sum(p and t for p, t in zip(predicted, is_people, strict=True))
        fp = sum(p and not t for p, t in zip(predicted, is_people, strict=True))
        recall = tp / positives if positives else 0.0
        precision = tp / (tp + fp) if tp + fp else 0.0
        points.append(SweepPoint(threshold=threshold, recall=recall, precision=precision))
    return points


def best_recall_at_precision(sweep: list[SweepPoint], min_precision: float) -> SweepPoint | None:
    """Highest recall with precision >= min_precision (highest threshold on ties)."""
    ok = [p for p in sweep if p.precision >= min_precision]
    return max(ok, key=lambda p: (p.recall, p.threshold)) if ok else None


def precision_at_recall(sweep: list[SweepPoint], min_recall: float) -> SweepPoint | None:
    """Best precision among thresholds that reach recall >= min_recall."""
    ok = [p for p in sweep if p.recall >= min_recall]
    return max(ok, key=lambda p: (p.precision, p.threshold)) if ok else None


def confusion_matrix(truth: list[str], predicted: list[str]) -> dict[str, dict[str, int]]:
    matrix = {t: dict.fromkeys(LABELS_V1, 0) for t in LABELS_V1}
    for t, p in zip(truth, predicted, strict=True):
        matrix[t][p] += 1
    return matrix


class PeopleResult(BaseModel):
    best_at_precision: SweepPoint | None
    at_goal_recall: SweepPoint | None
    missed_people: list[str]


class ConfigResult(BaseModel):
    variant: str
    mode: str
    embedded: int
    failed: int
    decode_ms_median: float | None
    embed_ms_median: float | None
    embed_ms_p95: float | None
    peak_rss_mb: float | None
    people: dict[str, PeopleResult]
    argmax_accuracy: float
    confusion: dict[str, dict[str, int]]


class PilotReport(BaseModel):
    pilot_root: str
    counts: dict[str, int]
    gate_recall: float
    goal_precision: float
    results: list[ConfigResult]
    skipped_variants: dict[str, str]
    verdict: str


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def people_result(names: list[str], scores: list[float], is_people: list[bool]) -> PeopleResult:
    sweep = people_sweep(scores, is_people)
    best = best_recall_at_precision(sweep, GOAL_PRECISION)
    missed = [
        name
        for name, score, positive in zip(names, scores, is_people, strict=True)
        if positive and (best is None or score < best.threshold)
    ]
    return PeopleResult(
        best_at_precision=best,
        at_goal_recall=precision_at_recall(sweep, GOAL_RECALL),
        missed_people=missed,
    )


def score_config(
    variant: str,
    mode: str,
    photos: list[PilotPhoto],
    run: VariantRun,
    centroids: dict[str, np.ndarray],
) -> ConfigResult:
    """Score one variant x mode. `people` is swept on two scores: `absolute` (people
    prompt-ensemble similarity) and `margin` (people minus the best other label)."""
    matrix = np.stack([centroids[label] for label in LABELS_V1])
    kept = [(p, e) for p, e in zip(photos, run.embeddings[mode], strict=True) if e is not None]
    scores = np.stack([e for _, e in kept]) @ matrix.T if kept else np.empty((0, len(LABELS_V1)))
    people_idx = LABELS_V1.index(PEOPLE)
    others = np.delete(scores, people_idx, axis=1)
    absolute = [float(s) for s in scores[:, people_idx]]
    margin = [float(s) for s in scores[:, people_idx] - others.max(axis=1, initial=-np.inf)]
    names = [p.name for p, _ in kept]
    is_people = [p.truth == PEOPLE for p, _ in kept]

    truth = [p.truth for p, _ in kept]
    argmax = [LABELS_V1[int(i)] for i in scores.argmax(axis=1)] if kept else []
    hits = sum(t == a for t, a in zip(truth, argmax, strict=True))
    embed_ms = run.embed_ms[mode]
    return ConfigResult(
        variant=variant,
        mode=mode,
        embedded=len(kept),
        failed=len(photos) - len(kept),
        decode_ms_median=statistics.median(run.decode_ms) if run.decode_ms else None,
        embed_ms_median=statistics.median(embed_ms) if embed_ms else None,
        embed_ms_p95=_p95(embed_ms),
        peak_rss_mb=run.peak_rss_mb,
        people={
            "absolute": people_result(names, absolute, is_people),
            "margin": people_result(names, margin, is_people),
        },
        argmax_accuracy=hits / len(kept) if kept else 0.0,
        confusion=confusion_matrix(truth, argmax),
    )


def gate_verdict(results: list[ConfigResult]) -> str:
    """PASS if any config/score reaches GATE_RECALL people recall at GOAL_PRECISION precision."""
    recalls = [
        pr.best_at_precision.recall
        for r in results
        for pr in r.people.values()
        if pr.best_at_precision
    ]
    return "PASS" if recalls and max(recalls) >= GATE_RECALL else "FAIL"


# --- Output ---


def _fmt(value: float | None, spec: str = ".1f") -> str:
    return "-" if value is None else format(value, spec)


def print_result(r: ConfigResult) -> None:
    typer.echo(f"\n== {r.variant} / {r.mode}  ({r.embedded} embedded, {r.failed} failed)")
    typer.echo(
        f"  latency: decode median {_fmt(r.decode_ms_median)} ms, embed median "
        f"{_fmt(r.embed_ms_median)} ms, p95 {_fmt(r.embed_ms_p95)} ms; "
        f"peak RSS {_fmt(r.peak_rss_mb, '.0f')} MB"
    )
    for kind, pr in r.people.items():
        b, g = pr.best_at_precision, pr.at_goal_recall
        typer.echo(
            f"  people [{kind}] @ precision>={GOAL_PRECISION:.0%}: "
            + (f"recall {b.recall:.1%} (t={b.threshold:.4f})" if b else "unreachable")
            + f"; @ recall>={GOAL_RECALL:.0%}: "
            + (f"precision {g.precision:.1%} (t={g.threshold:.4f})" if g else "unreachable")
        )
        if pr.missed_people:
            missed = ", ".join(pr.missed_people)
            typer.echo(f"    missed ({len(pr.missed_people)}): {missed}")
    typer.echo(f"  argmax accuracy {r.argmax_accuracy:.1%} (informational)")
    header = " ".join(f"{label[:5]:>6}" for label in LABELS_V1)
    typer.echo(f"  confusion (rows truth, cols argmax)  {header}")
    for truth, row in r.confusion.items():
        typer.echo(f"    {truth:>10}" + " " * 24 + " ".join(f"{row[p]:>6}" for p in LABELS_V1))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


@app.command()
def main(
    pilot: Annotated[
        Path, typer.Option(help="Pilot folder (with <pilot>/phaicull/labels.json).")
    ] = DEFAULT_PILOT,
    labels: Annotated[
        Path | None, typer.Option(help="Label file (default: <pilot>/phaicull/labels.json).")
    ] = None,
    models_dir: Annotated[Path, typer.Option(help="Directory with fetched models.")] = (
        DEFAULT_MODELS_DIR
    ),
    variant: Annotated[
        list[str] | None, typer.Option(help="Visual model file(s) to compare (repeatable).")
    ] = None,
    prompts: Annotated[Path, typer.Option(help="Prompt-embedding file.")] = DEFAULT_PROMPT_FILE,
    report: Annotated[
        Path | None, typer.Option(help="JSON report path (default: <pilot>.report.json).")
    ] = None,
) -> None:
    pilot = pilot.resolve()
    models_dir = models_dir.resolve()
    photos = discover_pilot(pilot, label_file=labels)
    counts = {label: sum(p.truth == label for p in photos) for label in LABELS_V1}
    typer.echo(f"Pilot {pilot}: {len(photos)} labeled photos " + str(counts))
    if counts[PEOPLE] == 0 or len(photos) == counts[PEOPLE]:
        typer.echo(
            f"Need labeled photos for 'people' and at least one other category in "
            f"{labels or label_file_path(pilot)} (run scripts/label_photos.py {pilot}).",
            err=True,
        )
        sys.exit(2)
    if counts[PEOPLE] < MIN_PEOPLE:
        typer.echo(f"WARNING: only {counts[PEOPLE]} people photos (plan asks for ~{MIN_PEOPLE}).")

    try:
        prompt_embeddings = load_prompt_embeddings(prompts)
    except PromptFileError as exc:
        typer.echo(str(exc), err=True)
        sys.exit(2)
    centroids = prompt_embeddings.label_centroids()

    loader = LoaderConfig()
    results: list[ConfigResult] = []
    skipped: dict[str, str] = {}
    for name in variant or list(DEFAULT_VARIANTS):
        model_path = models_dir / name
        if not model_path.is_file():
            skipped[name] = "not found (run scripts/fetch_models.py)"
            continue
        if not prompt_embeddings.matches_visual(_sha256(model_path)):
            skipped[name] = "SHA-256 not listed in the prompt file (rebuild prompt embeddings)"
            continue
        typer.echo(f"Embedding with {name} in a fresh worker…")
        with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as pool:
            run = pool.submit(
                embed_variant,
                model_path,
                [p.path for p in photos],
                loader.max_file_size_bytes,
                loader.max_image_dimension,
            ).result()
        if run.load_error:
            skipped[name] = run.load_error
            continue
        for mode in FrameMode:
            results.append(score_config(name, mode.value, photos, run, centroids))

    for name, why in skipped.items():
        typer.echo(f"Skipped {name}: {why}", err=True)
    if not results:
        sys.exit(2)
    for r in results:
        print_result(r)

    verdict = gate_verdict(results)
    out = report or pilot.with_name(pilot.name + ".report.json")
    out.write_text(
        PilotReport(
            pilot_root=str(pilot),
            counts=counts,
            gate_recall=GATE_RECALL,
            goal_precision=GOAL_PRECISION,
            results=results,
            skipped_variants=skipped,
            verdict=verdict,
        ).model_dump_json(indent=2)
        + "\n",
        encoding="utf-8",
    )
    typer.echo(
        f"\nGate [{verdict}]: people recall >= {GATE_RECALL:.0%} at precision >= "
        f"{GOAL_PRECISION:.0%} in some variant/mode. Report: {out}"
    )
    sys.exit(0 if verdict == "PASS" else 1)


if __name__ == "__main__":
    app()

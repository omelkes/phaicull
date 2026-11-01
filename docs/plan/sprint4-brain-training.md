# PLAN — Sprint 4: Brain Training, Benchmarking & Learned Scoring

**Status:** Draft — reopen before implementation. Notes below are inputs, not a locked spec.  
**Branch:** `sprint4-brain-training`  
**Date:** 2026-10-27, notes added 2026-10-28  
**TODO:** Sprint 4 (`TODO.md`)

---

## Product Intent & Vision

Sprint 2 gives Phaicull CLIP embeddings and content labels; Sprint 3 adds **smart perception** (faces, face sharpness, eyes open, smile) and a **Step 0 Heuristic Scorer** (hand-tuned weights).

However, hand-tuned rules hit three classic walls on real family photo libraries:
1. **Non-linear trade-offs in bursts:** In a 6-photo burst of kids, Photo A is slightly softer (`face_sharpness = 0.58`) with a huge smile (`smile = 0.92`), while Photo B is tack-sharp (`0.81`) with an awkward mid-speech mouth. Fixed linear weights struggle to balance threshold vs. preference trade-offs.
2. **Scene-dependent blur (the Sprint 1 Verification finding):** On 2026-10-21, 4 of 14 blurry photos in `.local-photos/benchmark/blurry/` scored higher than sharp photos (`0.702–0.835`) because busy scenes inflate global Laplacian variance, and some photos have no detected face (pets, sports action, back of child's head).
3. **Aesthetic & framing blind spots:** Technical + face metrics cannot tell if a subject's head is cut off at the frame edge, a finger covers half the lens, or the composition is pleasing. CLIP embeddings encode this semantic/visual information, and a lightweight learned head on top of CLIP + technical + face features can unlock it.

**Sprint 4 is the experimental ML & fine-tuning phase.** Its goal is to curate a ground-truth family benchmark, test three concrete model hypotheses against the Sprint 3 Heuristic baseline, and ship **only what measurably beats the heuristic** as a tiny (`< 5 MB`) `.onnx` model.

> **Safety valve (from `TODO.md`):** Sprint 4 is experimental. Because Sprint 3 already ships a working `HeuristicScorer` behind a clean `Scorer` interface, any Sprint 4 model that fails to beat the heuristic on the benchmark is discarded without blocking Sprint 5 (Native UI).

## Notes to pick up when this plan is reopened (2026-10-28)

Sprint 3's plan now has open questions. These change the baseline this sprint is allowed to claim it beats.

1. **The heuristic is judged in Sprint 3.** `scripts/verify_sprint3.py` covers blur-benchmark order, eyes separation, deterministic keepers, and a surviving user override. This sprint compares a learned scorer against that recorded baseline. It is not the first time those numbers are measured. If Sprint 3 defers activity grouping, burst Top-1 here is scored on the hand-labeled series in `labels.json`, joined by file identity, not by ephemeral `group_id`.

2. **Keeper storage may follow the label pattern** (`file_id`, `source=model|user`). Pairwise training labels stay in `labels.json`. Do not key them on `group_id`. See Sprint 3 Q1 and Q5.

3. **`face_vs_bg_blur_ratio` depends on the face gate and face-crop calibration.** Sprint 3 Q3 may keep the largest face even when it is under 0.5% of the frame, and calibrates dedicated `_FACE_VAR_LO` / `_FACE_VAR_HI` with a `256px` crop cap so `face_sharpness_score` and `blur_score` share a compatible `[0, 1]` scale. If the gate drops small subjects or the scales are uncalibrated, Experiment B either never sees the Sprint 1 failure (soft child, sharp leaves) or measures sensor-grain differences instead of focus. Re-read the feature list after Q3 is closed.

4. **Regret ≤ 5% depends on the junk rule.** A hard veto on the minimum EAR across every face will discard group photos and can make that target unreachable. The veto has to match Sprint 3 Q3 and Q4: largest face, and `None` means unknown, not closed.

5. **Experiment A assumes the Sprint 2 embedding.** The LAION aesthetic head is for ViT-B/32 512-d. If the Sprint 2 pilot picks a different CLIP, this experiment changes with it. Sprint 2 proposes ViT-B/32 and leaves the final call to its pilot gate.

6. **Eyes photos can be labeled once.** Sprint 3's draft goal needs a small open/closed set. The `benchmark/eyes_closed/` folder described below can be that set, then grow here. Agree the split when Sprint 3 is reopened so the same photos are not sorted twice.

7. **Start collecting bursts early.** Labeled bursts are the slowest input to this sprint, and 20–50 of them is the minimum for Top-1 to mean anything (with 30 bursts, one burst = 3.3%). While sorting photos for Sprint 2 (`labeling/`) and Sprint 3 (eyes set), drop real bursts into `.local-photos/bursts/` as they turn up. `labels.json` can be written later; the photos are the hard part. Report Top-1 / Top-2 / Regret with bootstrap confidence intervals, and keep a frozen held-out split that the Sprint 3 heuristic weights were never tuned on.

The rest of this file is the experiment design to reopen against. Weights, layer sizes, and the 75% / 90% / 5% targets stay hypotheses until the Sprint 3 baseline exists.

---

## Architecture: Two-Stage "Compute Once, Train Fast" Design

A critical architectural advantage of Phaicull's SQLite design:
- **Brawn (`phaicull scan`)** runs the heavy image decode, OpenCV filters, face landmarks, and CLIP vision backbone **once**, storing all scalar metrics and `clip_embedding` in `{folder}/phaicull/phaicull.db`.
- **Sprint 4 Training & Experiments (`scripts/train_*.py`)** read directly from `phaicull.db` + ground-truth labels (`labels.json`).
  - **Zero image decoding during training.**
  - Training and 5-fold cross-validation over 1,000+ photos takes **under 1 second on CPU**.
  - When a model wins, it is exported to `.models/scorer_v1.onnx` (`< 1 MB` MLP/linear head) and executed via the exact same `onnxruntime` infrastructure built in Sprint 2.

```
[phaicull.db]
  ├── Technical scalars (4-d): blur_score, brightness_score, brightness_deviation, contrast_score
  ├── Subject scalars   (6-d): has_face, face_count_norm, face_sharpness, face_vs_bg_blur_ratio,
  │                            eyes_open, smile
  └── Deep embedding  (512-d): L2-normalized CLIP vector
            │
            ▼
  Feature Vector x ∈ ℝ^522   (10 scalars + 512; the scalar ranker uses 10 + aesthetic_score = 11)
            │
            ├──► Sprint 3 HeuristicScorer (no training, baseline)
            ├──► Exp A: Pre-trained CLIP Aesthetic Head (zero-shot ONNX MLP)
            ├──► Exp B: Learned Subject/Scene Blur Classifier (fixes busy-scene blur)
            └──► Exp C: Pairwise Learning-to-Rank Head (Bradley–Terry / RankNet MLP)
```

---

## Detailed Design by Workstream

### 1. Dataset Curation & Local Labeling (`scripts/`, `.local-photos/`)

All real photos stay strictly inside gitignored `.local-photos/` (PRIVACY FIRST). We standardize two benchmark datasets:

#### A. Fault Detection Set (`.local-photos/benchmark/`)
Extends the Sprint 1 benchmark with the folders already started during Sprint 1 verification:
- `benchmark/sharp/` — clean, well-exposed keeper photos (with and without faces).
- `benchmark/blurry/` — out-of-focus, camera shake, motion blur (including busy backgrounds).
- `benchmark/eyes_closed/` — blinks and half-closed eyes.
- `benchmark/other-faults/` — underexposed, blown-out, finger-on-lens, bad framing.

#### B. Burst / Series Ranking Set (`.local-photos/bursts/`)
Real photo bursts/activities (20–50 groups of 3–10 photos each) accompanied by `.local-photos/bursts/labels.json`:
```json
{
  "schema_version": 1,
  "series": [
    {
      "series_id": "birthday_candles_01",
      "keepers": ["IMG_1042.JPG"],
      "acceptable": ["IMG_1041.JPG"],
      "discards": {
        "IMG_1040.JPG": "eyes_closed",
        "IMG_1043.JPG": "motion_blur"
      }
    }
  ]
}
```
- **Why burst labels instead of 1–10 ratings:** Humans are inconsistent at assigning "7/10 vs 8/10" across different days, but highly consistent at picking "which 1 photo in this 5-shot burst do I keep?" Each burst with $m$ keepers and $n$ discards automatically generates $m \times n$ pairwise training examples $(x_{\text{keep}} \succ x_{\text{discard}})$.
- **Synthetic Negative Augmentation (`scripts/augment_benchmark.py`):** Given sharp keeper photos, deterministically generate hard synthetic negatives (localized motion blur on the face crop, Gaussian defocus, gamma dark/blown shifts) to expand pairwise training coverage when real labeled bursts are small.

---

### 2. Feature Vector Assembly (`core/scoring/features.py`)

Builds a fixed-length, deterministic `np.ndarray` (`float32`) from a file's stored metrics:
- Missing face metrics (`NULL` when `face_count == 0`) are imputed cleanly with explicit indicator features (`has_face = 0.0`, neutral defaults `0.0`) so linear/MLP models can learn separate weights for portrait vs. non-portrait photos:
  1. `blur_score` $\in [0, 1]$
  2. `brightness_score` $\in [0, 1]$
  3. `brightness_deviation` $= | \text{brightness\_score} - 0.55 |$ (distance from ideal exposure)
  4. `contrast_score` $\in [0, 1]$
  5. `has_face` $\in \{0, 1\}$
  6. `face_count_norm` $= \min(\text{face\_count}, 5) / 5.0$
  7. `face_sharpness_score` (0.0 if no face)
  8. `face_vs_bg_blur_ratio` $= \text{face\_sharpness\_score} - \text{blur\_score}$ (0.0 if no face — captures subject-out-of-focus against sharp background!)
  9. `eyes_open_score` (0.0 if no face)
  10. `smile_score` (0.0 if no face)
  11. `clip_embedding` $\in \mathbb{R}^{512}$ (zeros if `heavy_features_enabled = false`)

---

### 3. The Three Experiments ("Try and Decide")

#### Experiment A — Pre-Trained CLIP Aesthetic MLP (`aesthetic_score`)
- **What:** Convert the open-weights **LAION Aesthetic Predictor V1 linear head for ViT-B/32** (a single $512 \to 1$ linear layer on L2-normalized embeddings) to `.models/clip_aesthetic.onnx`. It consumes the Sprint 2 embeddings directly.
- **Not V2:** the "improved" LAION aesthetic predictor (V2, $768 \to 1024 \to 128 \to 64 \to 16 \to 1$ MLP) is trained on **ViT-L/14** 768-d embeddings and cannot read ViT-B/32 vectors. Using it would require a second, much slower CLIP model in every scan; out of scope unless Sprint 2 switches backbones.
- **Where it runs:** `core/scoring/aesthetic.py`, in Brain, on stored embeddings. It is not a `BaseAnalyzer`: analyzers take a decoded image, this takes a vector.
- **Hypothesis:** Does a generic aesthetic score help identify well-composed photos and penalize accidental floor/pocket/finger shots?
- **Watch out:** Generic aesthetic models sometimes reward bokeh/motion blur as "artistic." We evaluate whether `aesthetic_score` improves Burst Top-1 when combined with technical/face gates, or hurts it.

#### Experiment B — Learned Blur / Subject Quality Classifier (`learned_blur_score`)
- **What:** Train a small model (Logistic Regression / 2-layer MLP) on `(blur_score, contrast_score, face_sharpness_score, face_vs_bg_blur_ratio, PCA(clip_embedding, 16))` to classify `sharp` vs. `blurry` on `.local-photos/benchmark/`.
- **Hypothesis:** CLIP embeddings + face-to-background sharpness delta encode whether the *subject* is blurry even when the background texture has high Laplacian variance.
- **Success target:** Beat Sprint 1's real-photo benchmark result (where 4/14 blurry photos scored above sharp ones) using leave-one-out / 5-fold cross-validation.

#### Experiment C — Pairwise Learning-to-Rank Scorer (`RankNet` / Bradley–Terry MLP)
- **What:** Train a compact ranking model $s_\theta(x) \in \mathbb{R}$ on burst pairs $(x^+, x^-)$ where $x^+$ is a human keeper and $x^-$ is a non-keeper from the **same group/burst**:
  $$\mathcal{L}(\theta) = \frac{1}{|P|} \sum_{(i, j) \in P} \log \left(1 + \exp\big(-(s_\theta(x_i^+) - s_\theta(x_j^-))\big)\right) + \lambda \|\theta\|_2^2$$
- **Architecture:** Compare:
  1. **L2-Regularized Pairwise Linear / Logistic Ranker** on the 10 scalar features + `aesthetic_score` (11 parameters — impossible to overfit even on 30 bursts, 100% interpretable weights).
  2. **Tiny 2-Layer MLP** ($522 \to 32 \to 1$ with dropout + strong L2 regularization) on scalar features + CLIP embedding.
- **Why both:** With a small personal dataset (e.g., 200–500 photos), a 512-d embedding can overfit quickly unless projected or regularized heavily. Testing the 11-feature linear ranker vs. the 522-d MLP tells us honestly whether raw CLIP dimensions add value over scalar features + `aesthetic_score`.

---

### 4. Evaluation Harness (`scripts/verify_sprint4.py`)

Mirrors `scripts/verify_sprint1.py` with quantitative metrics reported in a comparison table:

| Metric | Definition | Target vs. Sprint 3 Heuristic |
|---|---|---|
| **Burst Top-1 Accuracy** | $\%$ of labeled bursts where the model's highest-scored photo is in `keepers` | $\ge \text{Heuristic}$ (aim $\ge 75\%$) |
| **Burst Top-2 Hit Rate** | $\%$ of bursts where at least one `keeper` is in the model's top 2 | $\ge 90\%$ |
| **Regret (Bad Keeper Rate)** | $\%$ of bursts where the model's #1 pick is labeled in `discards` (e.g., closed eyes, blurry face) | $\le 5\%$ (hard constraint) |
| **Blur Benchmark Recall@Worst-N** | Number of true blurry photos in the lowest $N$ scores on `.local-photos/benchmark/` | Improve over Sprint 1 ($> 10/14$) |
| **Inference Overhead** | Extra latency per photo for the scorer head | $< 2\text{ ms}$ per photo on CPU |

---

### 5. Model Export & Pluggable Scorer Contract (`core/scoring/`)

- **Export without heavy runtime deps:**
  - A linear/MLP model is just 1–2 matrix multiplies + ReLU + Sigmoid:
    $$s(x) = \sigma(W_2 \cdot \text{ReLU}(W_1 x + b_1) + b_2)$$
  - We can export trained weights directly to `.models/ranker_v1.onnx` (using `onnx` helper in dev/training scripts) and run inference in production via `onnxruntime` (already installed in Sprint 2!).
- **Pluggable `BaseScorer` Contract (`core/scoring/base.py`):**
  - `HeuristicScorer` (Sprint 3 default, zero model files required).
  - `OnnxLearnedScorer` (Sprint 4 learned model, loaded from `.models/ranker_v1.onnx` when available and enabled in `phaicull.toml`).

---

## Decisions (Proposed for Acceptance)

```
Decision: Separate training dependencies (`scikit-learn` / `onnx` in `[dependency-groups] train`)
  from core runtime dependencies (`onnxruntime` + `numpy`).
Alternatives:
  A) Put PyTorch / scikit-learn into main `[project] dependencies` — bloats CLI install and
     Sprint 5 desktop app bundles by hundreds of MBs.
  B) Write SGD/BFGS optimizer from scratch in pure numpy — unnecessary when uv dependency groups
     can isolate dev/training tools cleanly.
Rationale: Production `phaicull scan` only ever runs inference via `onnxruntime`. Training scripts
  in `scripts/` use a dedicated `uv sync --group train` environment and export `.onnx`.
```

```
Decision: Pairwise within-burst ranking loss as the primary training objective.
Alternatives:
  A) Pointwise regression to 1–10 human scores — high label noise, poor calibration across scenes.
  B) Binary classification across the whole library — mixes scene preference with within-burst
     winner selection.
Rationale: Directly matches the product UX ("pick the best 1–2 photos from each burst/activity")
  and is much faster for a human to label (`labels.json`).
```

---

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Overfitting 512-d CLIP embeddings on a small family photo set | Always benchmark against (1) Sprint 3 Heuristic and (2) an 11-feature scalar-only ranker using GroupKFold cross-validation (grouped by burst/scene so frames from the same burst never split across train and test!). |
| Learned scorer picks an "artistic" photo with closed eyes | Keep hard safety gates (e.g. `eyes_open_score < threshold` or severe blur) as a veto before ranking keepers, minimizing Regret. |
| Not enough labeled bursts locally to train a deep MLP | Provide `scripts/augment_benchmark.py` for synthetic hard negatives + ship the pre-trained CLIP Aesthetic ONNX head + 11-feature logistic ranker which needs only ~20 bursts to calibrate. |

---

## Atomic Tasks (Implementation Order — One Commit Each)

- [ ] **S4.1 — Dataset Schema & Labeling Helper (`scripts/label_bursts.py`):** Define `labels.json` Pydantic schema for bursts and fault sets; CLI script to scan `.local-photos/bursts/`, auto-group candidates, and generate/validate `labels.json` templates + synthetic negative augmentations.
- [ ] **S4.2 — Feature Vector Extractor (`core/scoring/features.py`):** Pure function turning a file's DB metrics + `clip_embedding` into the standardized feature vector $x$ with face/non-face imputation and `face_vs_bg_blur_ratio`. Unit tests for portrait, landscape (0 faces), and missing-embedding cases.
- [ ] **S4.3 — Pre-trained CLIP Aesthetic Scorer (`core/scoring/aesthetic.py`):** Integrate the LAION V1 ViT-B/32 linear head (`.models/clip_aesthetic.onnx`) consuming stored `clip_embedding` to emit `aesthetic_score` $\in [0, 1]$ (map the head's ~1–10 output with `linear_norm`). Tests: known vector → expected score, missing embedding → `None`, wrong dimension / wrong `model_id` → `None` with one WARNING, determinism.
- [ ] **S4.4 — Training Pipeline (`scripts/train_scorer.py`):** Implement GroupKFold pairwise ranking trainer (comparing 11-feature Linear/Logistic Ranker vs. Tiny MLP on CLIP+scalars) and learned blur classifier; export winning weights to `.onnx`.
- [ ] **S4.5 — Pluggable `OnnxLearnedScorer` & Evaluation (`scripts/verify_sprint4.py`):** Wire `OnnxLearnedScorer` into `core/scoring/` with fallback to `HeuristicScorer`; run `scripts/verify_sprint4.py` comparing Heuristic vs. Learned on Top-1, Top-2, Regret, and Blur separation; record results in this plan and `docs/decisions.md`.

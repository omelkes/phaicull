# PLAN — Sprint 3: Smart Perception & Heuristic Culling

**Status:** Draft — reopen and answer the questions below before implementation  
**Branch:** `sprint3-smart-perception`  
**Date:** 2026-10-27, notes added 2026-10-28  
**TODO:** Sprint 3 (`TODO.md`)

---

## Product Intent & Vision

Sprint 1 gave Phaicull fast whole-image math (`blur_score`, `brightness_score`, `contrast_score`, `phash`) and near-duplicate grouping. Sprint 1 verification on 2026-10-21 revealed two fundamental limits of pure whole-image math:

1. **Scene texture masks subject blur:** Global Laplacian variance (`blur_score`) measures high-frequency energy across the entire frame. A motion-blurred or out-of-focus child in front of sharp foliage/brick scores higher (`0.702–0.835`) than a sharp portrait against a smooth background (`0.629`).
2. **Near-duplicates != activities:** `phash` Hamming distance ($\le 6$) catches burst frames that barely moved, but two photos of the same karting race from different angles have Hamming distance $\approx 32$.
3. **Metrics without decisions:** Sprint 1 stores raw metrics in SQLite, but does not yet tell the user **Keep vs. Discard** or pick the **1–2 best photos per group**.

**Sprint 3 ("Step 0" of Smart Image Processing)** makes the first keep/discard decision **without custom training**, using pre-trained local ONNX face models and a deterministic heuristic. CLIP embeddings and the ONNX runtime come from Sprint 2. This sprint does not train anything and does not rebuild that runtime.

```
Layer 1 (Sprint 1 - Done):       Global technical   -> blur, brightness, contrast, pHash
Layer 2 (Sprint 2):              What the photo is  -> CLIP embedding, content labels
Layer 3 (Sprint 3 - this plan):  Subject + decision -> face sharpness, eyes, smile, heuristic keeper
```

> **Renumbered 2026-10-28:** this file was the old Sprint 2 plan. Sprint 2 is now [`sprint2-filtering-labeling.md`](sprint2-filtering-labeling.md) (ONNX runtime, CLIP image embedding, labels). Do not reimplement those here. An earlier draft of this file still specified `ClipEmbeddingAnalyzer`, base64 embeddings in `metrics.value_text`, and "MobileCLIP or ViT-B/32". Those lines are removed. The CLIP model is Sprint 2's decision (proposed: ViT-B/32).

Sprint 4 ([`sprint4-brain-training.md`](sprint4-brain-training.md)) compares learned models against the heuristic this sprint ships. Sprint 4 is allowed to be discarded. The heuristic needs its own pass/fail in this sprint, or the UI would ship an unmeasured scorer.

## Draft goal (confirm when this plan is reopened)

> Face-aware focus fixes the known Sprint 1 blur misses: on `.local-photos/benchmark/`, the busy-scene blurry photos that scored about 0.70–0.84 rank below the sharp portraits. On a small eyes set, `eyes_open_score` separates open from closed at a threshold chosen here. Two scans produce the same keepers, and a user keeper override survives a rescan. Face models run on photos labeled `people`. Smile is stored and is not part of the pass gate.

The wall-clock ceiling is set when the landmark model is chosen (same machine as Sprint 1: 6 CPUs, 1,000 photos that already have CLIP embeddings). Do not copy Sprint 2's 15-minute number until that pilot exists.

Activity grouping is **not** in this goal until Q1 is answered.

---

## Open questions (answer before implementation)

### Q1. What is a group, for culling?

`files.group_id` is one foreign key. [`docs/grouping.md`](../grouping.md) says integer ids are ephemeral and must not be a long-lived identity for keeper choices. Sprint 1 rejected two group kinds for that reason (`docs/plan/sprint1-grouping.md`, alternative D).

Keeping 1–2 photos is the right action for a 3-frame burst. It is the wrong action for 40 photos of one kart session that are the same activity and different moments. A CLIP cosine graph is also transitive: union-find at a single threshold can chain a whole afternoon into one component.

**Recommendation:** cull on Sprint 1 near-duplicate groups. A singleton that is not hard junk stays a keep. If activity clusters stay in this sprint, store them on a second id, use them for browsing, and test that "karts" and "butterfly" do not merge. Do not calibrate that threshold in Sprint 4 and ship it here unverified.

**Status:** open. `docs/grouping.md` still says activity grouping "is Sprint 2". Update that contract only after this answer.

### Q2. Which face model?

YuNet (the Sprint 2 booster, if the pilot needs it) returns a box and five points. Eye aspect ratio needs eyelid landmarks. The six-point EAR formula in the table below is the dlib-68 convention. MediaPipe FaceMesh indices are different. "YuNet or BlazeFace or FaceMesh or PFLD" is not a decision.

**Before the four analyzers:** name the detector ONNX and the landmark ONNX, record the licence, measure milliseconds and RSS per worker, and run a blink pilot (about 20 open, 20 closed, including children and profiles). Same shape as Sprint 2's S2.2 gate. Dropping the `mediapipe` Python wheel still stands (decision below). The weights can be MediaPipe's, exported to ONNX.

### Q3. Which faces count, and how is face sharpness normalized across face sizes?

0.5% of a 12 MP frame (4032×3024) is about a 247 px box, roughly 6% of the width. A child in a wide playground or track shot is often smaller. That is the busy-background case this sprint exists to fix. A gate that drops distant bystanders also drops a small subject.

**Recommendation (which faces count):** always keep the largest face when the box is large enough for landmarks (on the order of 48–64 px). Apply an area gate only to the extra faces. Measure this on the actual blur-benchmark faces before freezing a number.

**Recommendation (face crop scale & normalization):** Sprint 1 `BlurAnalyzer` downscales the full 12 MP frame to `1024px` max edge and applies `log_norm(var, 5.0, 2000.0)`. A raw face crop from the full-resolution image can range from `50×50 px` (playground shot) to `800×800 px` (close portrait at native 12 MP sensor grain, where pixel-to-pixel noise inflates raw Laplacian variance). To make `face_sharpness_score` and `blur_score` share a compatible `[0, 1]` scale before blending $0.75 \cdot \text{face\_sharpness\_score} + 0.25 \cdot \text{blur\_score}$:
1. Cap large face crops to a consistent working size (e.g. `256px` max edge, `INTER_AREA`, never upscaling smaller faces),
2. Return `None` when the face crop is below the minimum landmark/sharpness size (e.g. `< 48px`), and
3. Calibrate dedicated `_FACE_VAR_LO` and `_FACE_VAR_HI` constants on `.local-photos/benchmark/` instead of reusing full-frame `_VAR_LO=5, _VAR_HI=2000` blindly.

**Blink junk:** score eyes on the largest face. The minimum across every face discards a good group photo because one person blinked. `eyes_open_score is None` (profile, sunglasses, failed landmarks) means unknown. It must not trip `eyes_open_score < eyes_open_min`.

### Q4. How does a missing metric affect the score?

Sprint 1 stores a missing metric as `NULL`. A weighted sum that treats `None` as `0` punishes profiles and failed landmark passes.

**Recommendation:** drop a missing term and renormalize the remaining weights. Hard junk flags fire only on a present value. The weights written below (0.45 / 0.25 / 0.10 / 0.10 / 0.10) are a hypothesis, the same way Sprint 1 marked `_VAR_LO` / `_VAR_HI` as provisional. `thresholds.blur_min` is 0.1 today and was chosen for global `blur_score`. Do not reuse it on the mixed focus score until the blur benchmark says so.

Smile can ship as a metric. It stays out of the pass gate (children's mouths, weight 0.10).

### Q5. Where does a keeper live?

Sprint 5 already promises a manual keeper override. A metric rewritten every scan erases it. `group_id` is the wrong key (Q1, and the grouping contract).

**Recommendation:** copy the Sprint 2 label pattern. A decision row keyed by `file_id` with `source = model|user`. The model row is recomputed from the current near-duplicate membership each scan. The user row wins and survives. Include the effective decision as an optional field when `--json` is implemented (Sprint 2's `files[].label` lands in that same contract).

### Q6. Does face inference run on every file, and how does Brawn know the label in one pass?

**Recommendation:** run face detection and landmarks only on `people` (Sprint 2 effective label). Screenshots and receipts still get Sprint 1 metrics. Confirm when this plan is reopened, and set the time ceiling from the Q2 pilot.

**Single-decode mechanism (`DEC-007` alignment):** In Sprint 2, Brain writes the `labels` table *after* `_process_files` commits embeddings and hints. However, face analyzers run *inside* Brawn (`process_file`) while `img: np.ndarray` is decoded in memory. To avoid decoding `people` photos a second time:
1. Sprint 2 keeps `classify_label(embedding, hints, thresholds)` as a pure, stateless numpy function using the tiny (~10 KB) precomputed prompt vectors.
2. Before dispatching a scan, Brain loads any existing `source='user'` label overrides (`dict[str, str]`, file path $\to$ label) and passes that lightweight map into the worker.
3. Inside `process_file`, right after computing the CLIP embedding and metadata hints on `img`, Brawn determines the effective label (`user` override if present, else `classify_label(...)`). Face analyzers then run immediately on the already-decoded `img` when the effective label is `people` (or always when CLIP weights are absent / `heavy_features_enabled` is configured for face-only testing).

### Q7. Should rescans skip unchanged files before adding two more ONNX models?

In Sprint 1–2, a rescan re-decodes every file and re-runs all analyzers even when `content_hash` in SQLite is unchanged. Once Sprint 3 adds face detection + face landmarks on top of CLIP, multi-scan workflows (`verify_sprint3.py` determinism + user-override checks, or incremental folder updates) pay $3\times$ ONNX cost per unchanged photo.

**Recommendation:** when reopening Sprint 3, consider adding a fast path that skips Brawn image decode and inference for files whose `(content_hash, status='ok', model_id)` and expected metrics are already present in SQLite.

---

## Execution order

1. **ONNX runtime and CLIP embeddings:** delivered by Sprint 2. This sprint adds face model paths under the same `ModelsConfig` and the same worker-cached session.
2. **Face model choice (Q2), then face perception.** `face_count`, `face_sharpness_score`, `eyes_open_score`, `smile_score`. Face sharpness is what fixes the Sprint 1 blur misses.
3. **Activity grouping:** only if Q1 says it is in this sprint. Otherwise it leaves with a note, and keepers use near-duplicate groups.
4. **Heuristic scorer, keepers, `--json` / `--report`.** Weights stay provisional until the draft goal is measured (`verify_sprint3.py`).

---

## Architectural decisions (proposed, still open with the questions above)

Sprint 2 implements the runtime (`onnxruntime`, session cache, missing-file skip) and the CLIP weights. The decisions below are why faces use that same runtime. Which face file is loaded is Q2, not this block.

```
Decision: Unified onnxruntime for all local AI inference (Face, Landmarks, CLIP, and Sprint 4 MLP).
  Do not add the `mediapipe` Python wheel. Instead, run MediaPipe BlazeFace/FaceMesh or YuNet
  landmark weights and CLIP vision encoders as standard `.onnx` files via `onnxruntime`.
Alternatives:
  A) `mediapipe` + `onnxruntime` — two C++ inference runtimes in Brawn workers, heavy wheel
     footprint, frequent Python 3.12+ / OS packaging friction with PyInstaller/Nuitka in Sprint 5.
  B) PyTorch (`torch`) — >700 MB dependency for CPU inference.
Rationale: One lightweight, cross-platform runtime (CPU default; CoreML on macOS, DirectML on
  Windows later). 100% offline; models live in `.models/` with SHA-256 verification.
```

```
Decision: Worker-scoped ONNX session cache + per-image FaceContext in Brawn.
  1) ONNX `InferenceSession` objects are loaded lazily once per worker process (keyed by model path)
     with `intra_op_num_threads=1` (since parallelism is across files via ProcessPoolExecutor).
  2) Each face metric remains a separate `BaseAnalyzer` subclass (preserving "one analyzer = one
     metric" per AGENTS.md), sharing a per-image cached `FaceDetectionResult` so face detection +
     landmarks run at most once per decoded image.
Alternatives:
  A) Load ONNX session inside `analyze()` per call — 50–200 ms overhead per image, breaks the
     < 5 min / 1k photos budget.
  B) One monolithic analyzer returning 4 metrics — breaks `BaseAnalyzer` contract v2 (DEC-007).
  (The "< 5 min / 1k" figure above is the Sprint 1 budget; the Sprint 3 ceiling comes from the Q2 pilot.)
Rationale: Keeps `BaseAnalyzer` stable and idempotent while avoiding $4\times$ duplicate face
  inference per photo and thread-oversubscription across multiprocessing workers.
```

```
Decision: Missing model weights degrade gracefully (`None` metric), never crash the scan.
  When `heavy_features_enabled = false` or a `.onnx` file in `.models/` is missing, smart analyzers
  return `None` (logged once at Scan start as WARNING, not per-file error spam).
Rationale: CI unit tests and fresh git clones without `.models/*.onnx` must still run Sprint 1
  scans cleanly. Unit tests for smart analyzers use tiny synthetic/mock ONNX sessions or committed
  micro-fixtures.
```

---

## Detailed Design by Workstream

### 1. ONNX infrastructure (`core/inference/`)

Inherited from Sprint 2: `core/inference/session.py`, `intra_op_num_threads=1`, `inter_op_num_threads=1`, missing file → `None`. This sprint only adds face paths under the same `Config.models`:

- `face_detector.onnx` — chosen in Q2
- `face_landmarks.onnx` — chosen in Q2 (this is the model that makes EAR possible)

`clip_visual.onnx` is Sprint 2. Do not pick MobileCLIP here. Sprint 2 proposes ViT-B/32 because a LAION aesthetic head exists in that space for Sprint 4.

### 2. Face Perception Analyzers (`core/analyzers/face_*.py`)
All inherit from `BaseAnalyzer` and use a shared per-image face extraction helper (`core/inference/face_pipeline.py`) keyed on `(path, image.shape)` for the current worker item. The area gate, whose eyes count, and the landmark index map are Q2 and Q3. The table is a starting sketch, not a frozen spec.

| Analyzer | `metric_name` | Output (`value_real`) | Starting sketch |
|---|---|---|---|
| `FaceCountAnalyzer` | `face_count` | `0.0, 1.0, 2.0, ...` | Count of faces that pass Q3. `None` is not used for "no face"; zero is a real measurement. |
| `FaceSharpnessAnalyzer` | `face_sharpness_score` | `[0.0, 1.0]` or `None` | Laplacian variance on the padded crop of the largest face (capped at e.g. `256px` max edge, no upscale; `None` if below min size ~48 px), `log_norm` with face-calibrated `_FACE_VAR_LO` / `_FACE_VAR_HI` (Q3). `None` if no eligible face. |
| `EyesOpenAnalyzer` | `eyes_open_score` | `[0.0, 1.0]` or `None` | EAR mapped with `linear_norm`. The classic formula $\text{EAR} = \frac{\|p_2 - p_6\| + \|p_3 - p_5\|}{2\|p_1 - p_4\|}$ only applies once Q2 names the landmark set and the index map. Starting range `linear_norm(ear, 0.12, 0.30)` is provisional. `None` if no eligible face, or if the visible eye is too uncertain (Q3: unknown must not become junk). |
| `SmileAnalyzer` | `smile_score` | `[0.0, 1.0]` or `None` | Mouth corner lift + mouth aspect ratio. Stored. Not in the draft pass gate. `None` if no eligible face. |

### 3. Activity grouping (`core/grouping/`)

Sprint 2 stores CLIP embeddings in the `embeddings` table. This sprint reads them. It does not run CLIP again and does not write embeddings into `metrics.value_text`.

Near-duplicates stay as they are: pHash Hamming ≤ 6 (DEC-009). That is the culling unit unless Q1 says otherwise.

Activity clustering ("karts" vs "butterfly") is Q1. A sketch, if it stays: a second cluster id, cosine on the Sprint 2 vectors, threshold chosen against a small hand-grouped set in this sprint. There is no default of 0.82, and Sprint 4 does not calibrate a threshold this sprint already shipped.

### 4. Heuristic scorer and keepers (`core/scoring/`)

Runs in Brain after metrics and grouping are committed. Everything in this section is a hypothesis until the draft goal is measured (Q4).

- **Effective focus** (the Sprint 1 fix):
  $$\text{focus} = \begin{cases} 0.75 \cdot \text{face\_sharpness\_score} + 0.25 \cdot \text{blur\_score} & \text{if a face score is present} \\ \text{blur\_score} & \text{if no eligible face} \end{cases}$$
  A sharp background should not rescue an out-of-focus face. If `face_sharpness_score` is `None`, use `blur_score` rather than treating the missing term as 0.
- **Composite `quality_score` ∈ [0, 1], provisional weights:**
  - Face present: `focus` 0.45, `eyes_open_score` 0.25, `smile_score` 0.10, exposure quality 0.10, `contrast_score` 0.10.
  - No face: `blur_score` 0.60, exposure quality 0.25, `contrast_score` 0.15.
  - Drop any `None` term and renormalize (Q4).
- **Hard junk, provisional:** `focus` below its own cutoff, brightness outside `[brightness_min, brightness_max]`, or a *present* `eyes_open_score` below `eyes_open_min`. A `None` eye score does not flag junk. Do not point the focus cutoff at today's `blur_min` (0.1) without measuring it.
- **Keeper:** among the non-junk files in a near-duplicate group, rank by `quality_score` (tie-break: smallest `file_id`) and mark the top K (default 1) as the model keeper. Ungrouped non-junk files stay keeps. Persist with the Sprint 2 source pattern (Q5), not as a metric that the next scan overwrites and not as a column on `group_id`.
- **Scorer interface:** `HeuristicScorer` implements `BaseScorer` (`core/scoring/base.py`): input is one file's stored metrics (plus its embedding, unused here), output is `quality_score` and junk reasons. Keeper selection calls the interface, not the class. Sprint 4's `OnnxLearnedScorer` plugs into the same interface, so the safety valve ("discard the learned model, keep the heuristic") is a config switch, not a refactor.

---

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Tiny background faces trigger false blink/blur penalties | Q3. Largest face stays if it is large enough for landmarks. Area gate applies to extra faces. Measure on the blur benchmark before freezing 0.5%. |
| The 0.5% gate drops the small subject this sprint is for | Same measurement. A wide shot of a child is often under 6% of frame width. |
| Raw face-crop Laplacian variance varies with crop resolution / sensor grain | Q3. Cap large face crops (e.g. `256px` max edge, no upscale), enforce min crop size (`~48px`), and calibrate `_FACE_VAR_LO` / `_FACE_VAR_HI` on `.local-photos/benchmark/` so `face_sharpness_score` matches `blur_score` scale. |
| Face inference blows the time budget or requires a second image decode | Q2 pilot sets the ceiling. Q6: Brawn evaluates `classify_label` + user-label override in the same pass as CLIP so faces run on `people` only without re-decoding `img`. `intra_op_num_threads=1`. Downscale before detection (starting point 640 px). |
| Profile / sunglasses yield a fake blink | Return `None` when landmark confidence is low. `None` does not flag junk (Q3, Q4). |
| Activity union-find merges a whole day, then keep-1 deletes good moments | Q1. Do not ship keep-1 on activity components. |
| User keeper override lost on rescan | Q5. `file_id` + `source=user`, same idea as labels. |
| Large `.onnx` files in Git | `.models/` stays gitignored. Sprint 2's `scripts/fetch_models.py` gains the face files (SHA-256). Scan never uses the network. |

---

## Atomic tasks (draft order — reopen before cutting commits)

- [ ] **S3.1 — Face model choice (Q2).** Named detector + landmark ONNX, licence, RSS, milliseconds per 12 MP photo, blink pilot. Extend `scripts/fetch_models.py`. Record the decision. No analyzer code in this commit.
- [ ] **S3.2 — Face pipeline.** `core/inference/face_pipeline.py` with the Q3 face rule and Q6 single-pass `people` gate in Brawn. Cache per `(path, shape)` inside the worker. Tests: 0 faces, 1 face, multiple faces, tiny background face, largest-face-kept, non-`people` skip.
- [ ] **S3.3 — Face analyzers.** Four `BaseAnalyzer` subclasses + 4-category tests (`docs/features_schema_v2.md`), including face-crop size cap (`256px`) and calibrated `_FACE_VAR_LO` / `_FACE_VAR_HI` for `face_sharpness_score`. Smile included; the pass gate does not depend on it.
- [ ] **S3.4 — Activity grouping, only if Q1 keeps it in this sprint.** Second cluster id on Sprint 2 embeddings. Hand-grouped "karts vs butterfly" check in this sprint. If Q1 defers it, this task leaves the sprint and keepers use near-duplicate groups.
- [ ] **S3.5 — Heuristic + keepers.** `BaseScorer` interface + `HeuristicScorer`. Provisional weights, `None` drops out, junk flags ignore unknown eyes. Keeper row on `file_id` with `source=model|user` (Q5). Tests: busy background does not rescue a soft face; best-in-burst wins; user row survives a rescan.
- [ ] **S3.6 — CLI `--json` and `--report`.** `phaicull scan <folder> [--json] [--report]`. Optional fields on `docs/json_contract_scan_v1.md`: Sprint 2 `files[].label` and `summary.labels`, plus the effective keeper. Rich keep/discard table.
- [ ] **S3.7 — Sprint 3 verification.** `scripts/verify_sprint3.py` against the draft goal (blur-benchmark order, eyes separation, deterministic keepers, override survives, time recorded). Results written back into this plan.

There is no task to rebuild ONNX session loading or CLIP. Those are Sprint 2.

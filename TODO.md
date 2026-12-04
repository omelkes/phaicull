# ✅ Project TODO

## 🏗 Sprint 0: Foundation

### 1. Decisions First (must be resolved before ANY code is written)

- [x] **Research and Decide:** SQLite via raw `sqlite3` or `SQLAlchemy` (document choice in docs/).
- [x] **Decide tool for structured logging.** The UI must be able to parse the log stream for real-time progress. Consider `loguru` for its structured logging and ease of use.
- [x] **Decide framework for CLI.** Should we use `typer` (preferred) or `click`.
- [x] **Decide Migration Strategy:** Decide how SQLite schema versioning and migrations will be handled (e.g., custom lightweight script vs. Alembic).
- [x] **Decision outputs:** All decisions above must produce a written record in `docs/decisions.md`.
- [x] **Architecture decision record (ADR-001):**
  - CLI-first execution model
  - SQLite default DB
  - Offline-first, plugin-based AI
  - Define contracts for UI integration (JSON output, progress reporting, DB schema)



### 2. Environment & Structure

- [x] **Environment:** Initialize Python 3.12 environment with `pyproject.toml`.
- [x] **Structure:** Create correct directory structure (see AGENTS.md). Setup `.gitignore`.
- [x] **Directory initialization:** Create `.models/.gitkeep` and `.projects/.gitkeep` so git-ignored directories exist in the repo without committing real content.



### 3. Database Foundation

- [x] **Schema Versioning implementation:** Implement the chosen migration strategy. Include a `schema_version` table seeded with `v1` in the initial setup.
- [x] **Persistence Scaffold:** Design & implement the base SQLite schema (Tables: `files`, `metrics`, `groups`, `projects`).
  - Project DB: `{project}/phaicull/phaicull.db` — tables `files`, `metrics`, `groups`. Registry DB: `.projects/registry.db` — table `projects`.



### 4. Shared Utilities & Testing (Depends on DB)

- [x] **Test infrastructure:** Create `tests/conftest.py` with shared pytest fixtures: synthetic valid image, zero-byte file, non-image file, extreme aspect ratio image, and a temp SQLite DB factory.
- [x] **MIME validation utility:** Implement `core/utils/mime.py` — magic byte checker for supported image types. 
- [x] **BaseAnalyzer scaffold:** Create `core/analyzers/base.py` with the abstract `BaseAnalyzer` class, input/output type contracts, and docstring.



### 5. Config & CLI

- [x] **Config system:** (YAML or TOML) to handle: thresholds (blur, brightness), burst window, and enable/disable heavy features.
- [x] **CLI Scaffold:** Create `cli.py` entry point with `rich` for terminal output.



## ⚙️ Sprint 1: Core Analyzer (The Junk Filter)



### 1. Contracts & Decisions First

- [x] **BaseAnalyzer wiring:** Confirm all Sprint 1 analyzers (Blur, Exposure, pHash) inherit from `BaseAnalyzer` before implementation begins. See `core/analyzers/blur.py`, `core/analyzers/exposure.py`, `core/analyzers/duplicates.py`, and `core/analyzers/__init__.py#get_sprint1_analyzers`, plus `docs/analyzers_sprint1.md`.
- [x] **JSON Contract:** Document the exact JSON structure the UI will expect from a scan. See `docs/json_contract_scan_v1.md`.
- [x] **Feature logging contract:** Define exact feature vector saved per image and version the feature schema (e.g., v1). See `docs/features_schema_v1.md`.
- [x] **Thumbnail Strategy:** Decide if thumbnails are stored as BLOBs in SQLite or as files in a `.cache` folder (Recommendation: `.cache` folder for DB performance). See `docs/thumbnails.md`.
- [x] **Progress Reporting Contract:** Decide standard way (stdout or status table in DB) to report % completion for UI progress bars. See `docs/progress_contract.md`.



### 2. Database Update

- [x] **Database:** Extend SQLite schema to store `file_path`, `hash`, `blur_score`, `brightness_score`. Schema 002 already supports these via `files` (file_path, content_hash) and `metrics` (generic key-value). Migration 003 adds `idx_metrics_metric_name`.
- [x] **Schema version wiring:** Update `schema_version` table (e.g., to `v2` or apply migration). Migration 003 bumps version to "003" via existing runner.
- [x] **DAO metrics:** Add `insert_metric(conn, file_id, metric_name, value_real, value_text)` (or upsert) in dao.py. All analyzer output is persisted via this method.



### 3. Infrastructure & Pre-processing (The Loader phase)

- [x] **Decode on test environment:** how to handle database? Clear after each test run or use in-memory database or cleanup on demmand? Resarch and decide overall testing strategy for the project.
- [x] **Test project structure:** Create two directories: (1) `tests/fixtures/images/` — committed basic images for unit tests; (2) `.local-photos/` — gitignored directory for real photo testing/training. Add `.local-photos/`* and `!.local-photos/.gitkeep` to .gitignore. Create `.local-photos/.gitkeep`. Document both in README or docs. 
- [x] **Format Support:** Add basic JPG/PNG + **HEIC** support (essential for iPhone photos). Runtime deps: `pillow`, `pillow-heif`, `opencv-python-headless`, `numpy`. HEIC registered via `pillow_heif.register_heif_opener()`. See `core/loader/image_loader.py`.
- [x] **MIME validation gate:** Call `core/utils/mime.py` at the start of every scan. Reject files that fail magic byte validation and log rejection to SQLite `status`. Wired into `core/scanner/walker.py` via `is_supported_image()`.
- [x] **EXIF orientation:** Implement auto-orientation in `core/utils/exif.py`. Read EXIF orientation tag and rotate/flip image data before passing to any analyzer. Uses `PIL.ImageOps.exif_transpose()`.
- [x] **High-Perf Image Loader:** Implement threaded/multiprocess image loading (using `ProcessPoolExecutor`). See `core/scanner/pipeline.py` (Brain dispatches to Brawn via `loop.run_in_executor`).
- [x] **Brain/Brawn pipeline:** Implement scan orchestration: Brain handles file-walking, I/O, and batch DB writes; Brawn (ProcessPoolExecutor) runs image loading and analyzers. Pass Path objects; never raw bytes between processes. See `core/scanner/` package.
- [x] **Image load safety:** Verify image dimensions and file size before decode to prevent decompression bombs (per AGENTS.md). Reject and log oversized images. Config: `loader.max_file_size_mb`, `loader.max_image_dimension`. See `core/loader/image_loader.py`.
- [x] **Path scope safety:** Ensure all scanned file paths stay within the scan folder root. Use Path.resolve(); reject or skip symlinks/paths that escape project scope. See `core/utils/path_safety.py`.
- [x] **Benchmark Set:** Create a 'Ground Truth' folder with 10 blurry and 10 sharp photos to test algorithm accuracy locally. Convention: `.local-photos/benchmark/blurry/` and `.../sharp/`. See `docs/testing_strategy.md`.



### 4. Core Analyzers (The Compute phase)

- [x] **Normalization Logic:** Implement utilities to normalize all metrics to comparable scales (0–1). See `core/utils/normalization.py`: `clamp01`, `linear_norm` (bounded metrics), `log_norm` (wide-dynamic-range metrics). Per-image deterministic (no dataset-relative scaling — keeps analyzers idempotent); NaN/inf → None (NULL metric).
- [x] **Blur Analyzer:** Laplacian Variance. Stable across resolutions (downscaled to 1024px working size), log-normalized to 0–1 (lower = blurrier). Calibration constants `_VAR_LO=5, _VAR_HI=2000` are provisional — tune against benchmark set in Verification.
- [x] **Exposure Analyzer:** Mean brightness, linearly normalized to 0–1 (0 = black, 1 = white); thresholds.brightness_min/max apply directly.
- [x] **Contrast Analyzer:** RMS contrast as separate `contrast_score` metric (one analyzer = one metric per AGENTS.md; split out of the original Exposure item). Grayscale std, `linear_norm(std, 0, 127.5)` — 0 = flat, 1 = theoretical uint8 max.
- [x] **Duplicates Analyzer:** Perceptual Hashing (pHash) to find near-matches. DCT-based via OpenCV (no new dependency); AC-median convention (brightness-shift robust); 64-bit hash as 16-char hex in `value_text`. Hamming-distance grouping is `[docs/plan/sprint1-grouping.md](docs/plan/sprint1-grouping.md)`.
- [x] **Analyzer tests:** Each analyzer (Blur, Exposure, Contrast, Duplicates) has 4-category tests: happy path, corrupted (truncated/zero-byte), invalid type (non-image), edge cases (1x1 px, extreme aspect ratio). Corrupted/invalid files are gated by the loader — verified end-to-end through the Brawn worker in each analyzer's test file.



### 5. Post-Processing (Grouping & Caching)

- [x] **Grouping Logic:** Visual near-duplicate clusters via pHash Hamming (not time), run at the end of every scan. Activity/scene groups wait for embeddings. Contract: `[docs/grouping.md](docs/grouping.md)`; DEC-009; plan: `[docs/plan/sprint1-grouping.md](docs/plan/sprint1-grouping.md)`.
- [x] **Thumbnailer:** 300px JPEG thumbnails at `phaicull/thumbs/thumb_<id>.jpg`, generated during each scan from the already-decoded image (no second decode). See `core/utils/thumbnail.py` and `[docs/thumbnails.md](docs/thumbnails.md)`.



### 6. CLI Integration & Resilience

Plan for this section: [`docs/plan/sprint1-cli-resilience.md`](docs/plan/sprint1-cli-resilience.md).

- [x] **CLI scan command:** `phaicull scan <folder> [--config]` (positional folder; no `--folder` flag).
- [x] **Deterministic scan mode:** Results are written in sorted discovery order, so the same folder gets the same `files.id` / `thumb_<id>.jpg` for any worker count. Fixed seeds: none needed (no randomness in Sprint 1 analyzers or grouping).
- [x] **Error handling:** Unreadable/corrupted images are skipped (`status=load_failed`), the reason is logged (WARNING) and stored in `files.status_reason`; the CLI summary lists failures by reason. **Migration 004** adds the nullable column (additive; old rows read NULL). DEC-010.
- [x] **Interrupt handling:** Ctrl+C keeps committed batches, rolls back the partial batch (and its new thumbnails), cancels queued files, skips grouping, prints "Scan interrupted" to stderr and exits 130. Workers ignore SIGINT; repeated Ctrl+C (or `uv run` forwarding) cannot abort cleanup. Verified end-to-end with `uv run` on 400 photos.



### 7. Verification

Plan for this section: [`docs/plan/sprint1-verification.md`](docs/plan/sprint1-verification.md).

- [x] **Sprint 1 success check** — `scripts/verify_sprint1.py run` (final run 2026-10-21, exit 0, 6 CPUs; details in the plan):
  - [x] Scan 1k photos < 5 minutes — 168.2 s for 1000 generated 12 MP JPEGs.
  - [x] Duplicate groups are stable across runs — 100 groups, identical membership in both scans (all 100 planted near-duplicates found).
  - [x] Blur ranking correctly surfaces worst 10 images in the Benchmark Set — real photos (14 blurry, 10 sharp): 10/10. Separation is not perfect: 3 blurry photos and 1 motion-blur photo of busy scenes score above some sharp ones (Laplacian variance depends on scene content) → Sprint 3+ blur model.



## 🏷 Sprint 2: Filtering & Labeling (Find the Family Photos)

Plan for this sprint: [`docs/plan/sprint2-filtering-labeling.md`](docs/plan/sprint2-filtering-labeling.md).
Goal: label 1,000 phone photos (`people`, `screenshot`, `document`, `nature`, `other`) in ≤ 15 min machine time, offline, `people` recall ≥ 95% / precision ≥ 90%; uncertain photos fall through to `other`; labels in DB; export by label (`copy` or `link`; `move` is Sprint 6).

### 1. ONNX Inference Foundation
- [x] **Unified ONNX Runtime (`core/inference/`):** Add `onnxruntime` (CPU, `intra_op_num_threads=1` per Brawn worker), `ModelsConfig` in `phaicull.toml`, and worker-cached `InferenceSession` loader in `.models/` with graceful `None` fallback when model weights are absent. `heavy_features_enabled` defaults to true in `core/config.py` and `phaicull.toml.example`; false is the opt-out.
- [ ] **CLIP model selection, fetch script & pilot gate:** Choose model (licence, speed, memory per worker), `scripts/fetch_models.py` with SHA-256, precomputed prompt text embeddings. ~100-photo pilot (`.local-photos/labeling-pilot/`, disjoint from the verification set) before migration 005; if `people` recall is far from 95%, add YuNet or revise the goal first.
  - [x] Tooling: `scripts/fetch_models.py` (pinned `Xenova/clip-vit-base-patch32`, fp32 + int8, SHA-256), `core/inference/clip.py` preprocessing (center crop / pad), `PROMPTS_V1` + committed `core/labeling/clip_vit_b32_prompts_v1.json` (pure-Python BPE, matches HF tokenizers), `scripts/pilot_sprint2.py`.
  - [ ] Label ~100 photos in `.local-photos/labeling-pilot/` with `scripts/label_photos.py` (≥ ~40 `people`/`family`), run `scripts/pilot_sprint2.py`, apply the gate, pick fp32 vs int8 and crop vs pad, record the DEC.

### 2. Storage & Signals
- [ ] **Migration 005 — `embeddings` + `labels` tables:** DAO methods; user labels (`source='user'`) survive rescans; contract `docs/labels.md`. Embedding payload on `FileResult`; `AnalyzerResult` stays scalar (DEC-011).
- [ ] **CLIP vision embedding (worker):** L2-normalized CLIP image embedding via ONNX, stored in `embeddings`. Reused by Sprints 3–4.
- [ ] **Metadata hints:** screenshot hints (camera EXIF, PNG, screen-size match, file name). Parent directory is not a hint.

### 3. Labeling & CLI
- [ ] **Labeler (`core/labeling/`):** Pure `classify_label(embedding, hints, thresholds)` function (reusable in Brawn for Sprint 3 single-pass face gating) + Brain DB pass writing `model` labels after each scan; visual floor on non-filename metadata hints so stripped-EXIF messaging photos stay `people`; fixed decision order screenshot → people → document/nature → `other` (uncertainty bucket).
- [ ] **Threshold calibration:** freeze the thresholds (including the visual screenshot floor for hints) on the pilot set only; never tune on the verification set.
- [ ] **CLI `phaicull label list|set|clear`:** view counts, correct labels; `<file>` accepts relative/absolute path, exported symlink (`Path.resolve()`), or unique bare filename.
- [ ] **CLI `phaicull export --label <l> --to <dest> [--mode copy|link] [--dry-run]`:** copy default, never overwrite, destination outside the scan root, missing-on-disk files skipped and counted. No `move`.

### 4. Verification
- [x] **Hand-labeling helper (`scripts/label_photos.py`, `core/labeling/ground_truth.py`):** offline Tkinter window + shared `<folder>/phaicull/labels.json` schema (`label_file_path(folder)`; version 1, relative POSIX keys, `[]` = reviewed/none) with 5 tag groups across sprints — Content (`people`, `screenshot`, `document`, `nature`, `animal`, `other`), Who (`family`, implies `people`), Technical (`excellent` | `iffy`, `blurry` = subject, `noisy`, `dark`, `overexposed`, `bad_framing`; `excellent` clears defects), Moment (`happy`, `lovely`, `great_moment`, `eyes_closed`, `awkward`, `bad_moment`), Verdict (`good` | `bad`, at most one), Source (`ai_made` = generated or reworked with AI) — guide in [`docs/labeling_guide.md`](docs/labeling_guide.md) — `Delete`/`Backspace` moves a photo to `<folder>/phaicull/excluded/` and drops its labels — and `sprint2_label_for` precedence mapping. Letter shortcuts (underlined), ASCII-only widget text, controls stay visible for tall photos. No new dependency.
- [ ] **Sprint 2 success check (`scripts/verify_sprint2.py`):** hand-labeled `.local-photos/labeling/` (`phaicull/labels.json`, ~1,000 photos, Sprint 2 v1 label derived via `sprint2_label_for` precedence); time, `people` recall/precision, determinism, override survives rescan, export.



## 🧠 Sprint 3: The Smart Perception (Local AI Inference & Heuristic Culling)

Plan for this sprint: [`docs/plan/sprint3-smart-perception.md`](docs/plan/sprint3-smart-perception.md).
Draft — reopen before implementation. Open questions in the plan (culling unit vs activity groups, which landmark model, which faces count & face-crop normalization, `NULL` handling, where a keeper is stored, single-pass `people` gate in Brawn, unchanged-file rescan skip). Reuses the ONNX runtime, CLIP embeddings, and pure `classify_label` helper from Sprint 2.
Draft goal: face-aware focus fixes the known Sprint 1 busy-scene blur misses; eyes open/closed separate on a small set; keepers are deterministic and a user override survives a rescan. Smile is stored and is not in the pass gate. Activity grouping is not in the goal until its question is answered.

### 1. Subject Perception (Faces & Expressions — Priority 1)
- [ ] **Face model choice:** named detector + landmark ONNX, licence, speed, blink pilot, before analyzer code.
- [ ] **Face & Landmark Pipeline (`core/inference/face_pipeline.py`):** Per-image cached face detection + landmarks, gated on effective `people` label in the same single decode pass. Largest face stays if it is large enough for landmarks; area gate is for extra faces (question in the plan, do not freeze 0.5% yet).
- [ ] **Face Analyzers (`core/analyzers/face_*.py`):** Four idempotent `BaseAnalyzer` subclasses with 4-category tests (`docs/features_schema_v2.md`):
  - [ ] `face_count` — number of eligible detected faces.
  - [ ] `face_sharpness_score` — Laplacian sharpness on detected face crops (capped working size e.g. 256px, calibrated `_FACE_VAR_LO` / `_FACE_VAR_HI`; fixes Sprint 1 busy-background blur ranking).
  - [ ] `eyes_open_score` — Eye Aspect Ratio; unknown (`None`) is not a closed eye.
  - [ ] `smile_score` — mouth curvature / expression score from landmarks (stored, not in the pass gate).

### 2. Scene Perception & Activity Grouping (Priority 2, open)
- [ ] **Activity / Scene Grouping (`core/grouping/`):** Only if the plan's group question keeps it in this sprint. Otherwise keepers use Sprint 1 near-duplicate groups. One `group_id` cannot be both a burst and an activity; see [`docs/grouping.md`](docs/grouping.md).

### 3. Heuristic Scoring, "Best-Of" Keepers & CLI Output (Priority 3)
- [ ] **Heuristic Scorer & "Best-Of" Logic (`core/scoring/`):** Provisional weights. Missing metrics drop out of the sum. Hard junk ignores unknown eyes. Keeper row on `file_id` with `source=model|user` (user override survives a rescan). `HeuristicScorer` implements a `BaseScorer` interface (`core/scoring/base.py`) so the Sprint 4 learned scorer plugs in without changing callers. Top keeper inside a near-duplicate group; ungrouped non-junk stays keep.
- [ ] **CLI Finalization (`--json` & `--report`):** Emit the `docs/json_contract_scan_v1.md` JSON output (optional label + keeper fields) and a human-readable "Keep vs. Discard" report table on `phaicull scan`.
- [ ] **Sprint 3 success check (`scripts/verify_sprint3.py`):** blur-benchmark order, eyes separation, deterministic keepers, override survives, time recorded.



## 💡 Sprint 4: The Brain Training & Experimentation (Learned Scoring & Fine-Tuning)

Plan for this sprint: [`docs/plan/sprint4-brain-training.md`](docs/plan/sprint4-brain-training.md).
Draft — reopen before implementation (notes in the plan: heuristic is already measured in Sprint 3, labels join on file identity, face-gate and junk-rule questions change the features and the regret target).
Sprint 4 is experimental and builds on the cached SQLite features/embeddings from Sprints 2–3. Any model that does not beat the Sprint 3 Heuristic Scorer on the benchmark is discarded without blocking Sprint 5.

### 1. Dataset Curation & Local Labeling (`.local-photos/`)
- [ ] **Benchmark & Burst Dataset (`scripts/label_bursts.py`):** Standardize `.local-photos/benchmark/` (blurry, sharp, eyes_closed, other-faults) and `.local-photos/bursts/` (`labels.json` with human `keepers` and `discards` per burst + synthetic hard-negative augmentations).

### 2. Feature Pipeline & Zero-Shot Aesthetic Baseline
- [ ] **Feature Vector Assembler (`core/scoring/features.py`):** Assemble fast technical + subject/face (`face_vs_bg_blur_ratio`) + 512-d CLIP embeddings directly from `phaicull.db` (zero image re-decoding during training).
- [ ] **Pre-trained Aesthetic Scorer (`core/scoring/aesthetic.py`):** Integrate the open-weights LAION aesthetic V1 linear head for ViT-B/32 (`.models/clip_aesthetic.onnx`) mapping stored `clip_embedding` to `aesthetic_score` ($0..1$). Runs in Brain on stored embeddings; not a `BaseAnalyzer` (its input is a vector, not an image).

### 3. Model Training & Ranking Experiments ("Try and Decide")
- [ ] **Learned Subject-Blur Classifier (`scripts/train_scorer.py`):** Train and cross-validate a blur detector combining global blur, `face_vs_bg_blur_ratio`, and CLIP features to fix busy-scene blur false negatives.
- [ ] **Pairwise Learning-to-Rank Scorer (`scripts/train_scorer.py`):** Train Bradley–Terry / RankNet pairwise models on within-burst preferences (`keepers` $\succ$ `discards`), comparing an interpretable 11-feature scalar ranker against a regularized MLP on `CLIP + scalars`.

### 4. Evaluation & ONNX Export
- [ ] **Model Export & Pluggable Scorer (`core/scoring/`):** Export winning model weights to `.models/ranker_v1.onnx` (`< 5 MB`) and wire `OnnxLearnedScorer` with automatic fallback to `HeuristicScorer`.
- [ ] **Sprint 4 Verification (`scripts/verify_sprint4.py`):** Benchmark Sprint 3 Heuristic vs. Sprint 4 Learned Scorer on Burst Top-1 Accuracy, Top-2 Hit Rate, Regret Rate ($\le 5\%$), and Blur Benchmark separation.



## 🖼 Sprint 5: Native UI (The Viewer)

- **Data Protocol:** Establish the "Watcher" pattern (UI reads SQLite as the Python CLI populates it).

- [ ] **macOS (SwiftUI):** 
  - [ ] Watcher for CLI output and SQLite changes
  - [ ] Grid View using lazy loading for thumbnails.
  - [ ] Detail View with "Metrics Overlay."
  - [ ] Filtering for different score
  - [ ] **Manual Keeper Selection** User should be override AI decision about selected photo.   
  - [ ] **Interaction:** Keyboard shortcuts for "Keep (K)" / "Discard (X)".
- [ ] **Windows (.NET 8 / WinUI 3):**
  - [ ] Watcher for CLI output and SQLite changes
  - [ ] Grid View using lazy loading for thumbnails.
  - [ ] Detail View with "Metrics Overlay."
  - [ ] Filtering for different score
  - [ ] **Manual Keeper Selection** User should be override AI decision about selected photo.   
  - [ ] **Interaction:** Keyboard shortcuts for "Keep (K)" / "Discard (X)".
- [ ] **Packaging:** Research and setup PyInstaller or Nuitka to bundle the Python core as a standalone executable for the macOS/Windows installers.



## 🚀 Sprint 6: Refinement & Active Learning

- [ ] **Export Workflow:** `export --mode move` (rewrites or deletes `files` rows; meets the stale-row bug), plus "Move Discarded to Trash" / "Copy Keepers to Folder". Sprint 2 ships `copy` and `link` only.
- [ ] **User Feedback Loop:** Store user "overrides" in SQLite (if user keeps a photo AI hated).
- [ ] **Personalization:** Basic script to re-train the Aesthetic Scorer based on user's local "Keep" history.
- [ ] **RAW Support:** Integrate `rawpy` for professional camera support.



## 🐞 Bugs / Tech Debt (found during 2026-07-03 code review — ALL FIXED 2026-07-03)

- [x] **Analyzer errors not counted:** `FileResult.analyzer_errors` now records analyzers that raise; pipeline sums into `ScanSummary.analyzer_errors`; CLI displays it.
- [x] `skipped_mime` **never incremented:** `discover_files()` now returns `DiscoveryResult(valid, rejected_mime)`; MIME-rejected files get a `files` row with status `skipped_invalid_mime` (per JSON contract) and are counted in `ScanSummary.skipped_mime`. Walker also excludes the project's own `phaicull/` data dir from scans (prevents the DB recording itself on rescan).
- [x] **Rescan wipes** `group_id`**:** `insert_file()` upsert now uses `COALESCE(excluded.group_id, files.group_id)` — rescans (group_id=None) preserve grouping; explicit non-NULL still updates.
- [x] **Double-decode design flaw:** Analyzer contract v2 — `analyze(image: np.ndarray, path: Path)`. Worker decodes once and shares the array. Decision recorded as DEC-007 in `docs/decisions.md` (changed while all analyzers were stubs; no migration needed).
- [x] **Worker pool size hardcoded:** now `os.cpu_count()` by default, overridable via `[scanner] max_workers` in phaicull.toml.
- [x] **Supported-format mismatch:** decided to keep GIF/WebP (DEC-008); README and loader docs updated to list JPEG/PNG/HEIC/GIF/WebP.
- [x] **No linter/type-checker/CI:** added `ruff` + `mypy --strict` (dev deps, config in pyproject.toml) and `.github/workflows/ci.yml` (ruff + mypy + pytest). Both pass clean on `core/`.



## Ongoing

- [ ] Keep TODO aligned with actual code structure. Detailed plans live in `[docs/plan/](docs/plan/README.md)`; TODO stays a checklist.
- [ ] Move completed tasks into CHANGELOG or release notes
- [ ] **Rows for moved/deleted files are never removed:** a rescan keeps `files` rows (status `ok`, metrics, groups, thumbnails) for files no longer on disk, so they still show up as photos. Needs a "missing" status or pruning step (schema/contract decision). Found 2026-10-21 (Sprint 1 verification, after re-sorting the benchmark).
- [ ] **Orphan thumbnails after a hard kill:** a SIGKILL between thumbnail rename and batch commit can leave `thumb_<id>.jpg` with no row (upsert advances AUTOINCREMENT, so the id is not reliably reused). Consider sweeping `thumbs/` for ids not in `files` at scan start. Found 2026-10-11 (Sprint 1 §6).
- [ ] **Default models dir breaks when installed/bundled:** `core/config.py` `DEFAULT_MODELS_DIR` is `Path(__file__).parent.parent / ".models"`, which points into site-packages or the PyInstaller/Nuitka bundle outside a dev checkout. Decide the installed location with the Sprint 5 packaging task. Found 2026-11-01 (S2.1 review).
- [ ] **Schema pragmatism:** start denormalized, refactor after Sprints if needed
- [x] Fix `schema_version` numeric ordering bug in migrations (TEXT vs integer ordering)

---



## 🧭 DESIGN NOTES (for humans + AI agents)

The following section is NOT a task list.
It documents how to think about photo quality, ranking, and training.
It exists to guide future implementation and AI-assisted development.

## Training a “Best Photo” Model (broad plan)

The goal is not “beauty”. It’s **pick the best family shot**: sharp faces, open eyes, good exposure, low noise, pleasant moment.

### Step 0: Start with a strong baseline (no training)

- Use deterministic metrics + face/eyes signals as inputs
- Add simple heuristics per use case (kids photos):
  - prefer photos with faces
  - prefer open eyes / non-blinking
  - prefer higher sharpness on faces (not background)
  - avoid extreme highlights/shadows



### Step 1: Collect training data (privacy-friendly)

Two practical labeling strategies:

1. **Pairwise ranking** (recommended): show A vs B from the same burst/scene and pick the better one.
2. **Keep/Discard**: mark photos you would keep.

Pairwise labels are easier and more consistent than absolute 1–10 scores.

Where to get examples:

- your own family sets (local)
- opt-in community dataset (only if contributors agree)
- synthetic “bad” augmentations: blur, noise, exposure shifts (to teach robustness)



### Step 2: Represent images (features)

Tiered feature approach:

- **Fast features**: blur/brightness/noise/resolution + EXIF + face count
- **Deep features** (later): CLIP embeddings or a lightweight vision backbone
- **Face-focused features**: crop faces and embed them; score sharpness/eyes on face crops



### Step 3: Train the model (simple first)

Start small and interpretable:

- **Learning-to-rank** model (pairwise):
  - inputs: feature vectors (fast + deep embeddings)
  - model: Logistic Regression / XGBoost / small MLP
  - loss: pairwise (Bradley–Terry / RankNet style)

This produces a “preference score” that is excellent for burst selection.

### Step 4: Evaluate realistically

- Evaluate per **photo series** (burst/group), not only per-image
- Metrics: Top-1 accuracy in burst, Top-k hit rate, and “regret” (how often the chosen photo is worse)
- Keep a small “gold set” of your curated albums for regression tests



### Step 5: Ship as a plugin (offline default)

- Ship a small default model file with the app
- Provide a **plugin interface** so users can swap models (local) or optionally use cloud
- Optional future: personal fine-tuning on-device (never uploading photos)



### Step 6: Active learning loop (the secret sauce)

- When user overrides a choice (keeps a photo we’d discard), store that as a new label
- Periodically retrain a personal model (optional)


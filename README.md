# 📸 Phaicull

> **Your AI second-set-of-eyes for family photos.**

**Phaicull** (pronounced *fai-cull*) is an open-source assistant for parents and photographers to reclaim their storage and time.

Fast, offline-first photo culling: find blurry, dark, duplicate, and low-quality shots, then keep only the best. 

## ❓ Why
Parents and enthusiasts with a "camera roll avalanche" need a tool that:
- **Works offline** by default (Privacy is non-negotiable for family photos).
- **Scans fast** and provides actionable sorting/filtering.
- **Identifies the "Best"** photo from a set of near-identical shots automatically.
- **Stays open source** and extensible for the community.

## 🎯 The Vision
Modern smartphones make it too easy to take 50 photos of a single moment — mixed right alongside receipts, shopping lists, and screenshots. Most are "junk" (blurry, eyes closed, screenshots, or near-identical). Phaicull helps you:
1. **Find the Family Photos:** Automatically separate `people` photos from screenshots, documents, and random clutter, and export them cleanly.
2. **Identify the Junk:** Quickly isolate blurry, dark, or blinked photos.
3. **Select the Best:** Group near-duplicates and suggest the sharpest keeper.
4. **Protect Privacy:** No cloud. No subscriptions. Everything runs 100% locally. I dont plan to add online models, but it is opensource, so it is your choice.

## 🧠 Intelligent Scoring
Phaicull uses a multi-layered approach to analyze your library:
1. **Technical Layer:** Focus/Blur detection, exposure, contrast, and perceptual hashing (OpenCV).
2. **Content & Filtering Layer:** Zero-shot semantic labeling (`people`, `screenshot`, `document`, `nature`, `other`) using local **CLIP embeddings** (ONNX Runtime) + metadata hints.
3. **Subject Layer:** Face detection, subject focus (`face_sharpness_score`), eye-tracking (open/closed EAR), and smile detection (ONNX Runtime).
4. **Ranking Layer:** Deterministic heuristic keeper selection, followed by optional learned pairwise ranking on top of CLIP + subject metrics.

## 🛠 Development Setup
- **Python:** 3.12+
- **Package manager:** [uv](https://docs.astral.sh/uv/) (recommended)
- **Install:** `uv sync` — creates a virtual environment and installs dependencies from `pyproject.toml`
- **Run tests:** `uv run pytest`
- **CLI:** `uv run phaicull --help` or `uv run phaicull scan <folder>`. Each scan also groups
  visual near-duplicates (pHash, not time); see [`docs/grouping.md`](docs/grouping.md).
  Ctrl+C stops a scan safely (exit code 130): finished batches stay saved, and the
  next scan picks up the rest.
- **Models (Sprint 2 labeling, in progress):** `uv run python scripts/fetch_models.py` downloads
  the pinned CLIP ViT-B/32 ONNX weights (MIT, ~440 MB, SHA-256 checked) into `.models/`. This is
  the only step that uses the network; `phaicull scan` never downloads anything, and without the
  weights it runs the Sprint 1 metrics only. The labeling pilot is
  `uv run python scripts/pilot_sprint2.py` (see the Sprint 2 plan).

**Supported image formats:** JPEG, PNG, HEIC/HEIF (iPhone), GIF, WebP. Files are
validated by magic bytes, not extension; anything else is recorded as skipped.

**Sprint 1 verification** (speed, blur ranking, grouping stability; pass rules in
[`docs/plan/sprint1-verification.md`](docs/plan/sprint1-verification.md)):

```bash
uv run python scripts/verify_sprint1.py generate          # ~2 GB of 12 MP test photos in .local-photos/synthetic/
uv run python scripts/verify_sprint1.py run --photos .local-photos/synthetic/photos \
    --benchmark .local-photos/benchmark                   # real blurry/ + sharp/ photos (≥ 10 blurry)
```

Exit code 0 = all passed, 1 = a check failed, 2 = a check could not run (not enough photos).

**Hand-labeling test photos** (small offline Tkinter window; format in `core/labeling/ground_truth.py` and the script docstring):

```bash
uv run python scripts/label_photos.py .local-photos/labeling-pilot   # writes .local-photos/labeling-pilot/phaicull/labels.json
```

Tag groups per photo (any combination, reusable across Sprints 2–4 and family/identity filtering):
- **Content:** `people` (`P`), `screenshot` (`S`), `document` (`D`), `nature` (`N`), `animal` (`M`), `other` (`O`)
- **Who:** `family` (`F`, automatically includes `people`)
- **Technical:** `blurry` (`B`; the subject, not a soft background), `noisy` (`I`; grain, dots, blocky artifacts), `dark` (`K`), `overexposed` (`E`)
- **Moment:** `happy` (`H`), `lovely` (`L`), `great_moment` (`R`), `eyes_closed` (`C`), `awkward` (`W`; odd expression or pose), `bad_moment` (`T`)
- **Verdict:** `good` (`G`) or `bad` (`A`) — would you keep it; at most one, none = ordinary

Technical and Moment tags may disagree: a slightly blurry photo with a lovely moment can still be `good`.
The shortcut letter is underlined on each checkbox in the window.

Navigation: `→`/`Space`/`Enter` = done and next, `←` = back, `U` = next unlabeled, `Esc`/`Q` = quit.
`X`/`Delete` excludes a photo from the dataset: it moves to `<folder>/phaicull/excluded/` (never deleted; scans and the labeler skip it) and its labels are dropped. Move it back by hand to undo.
Every change is saved immediately; reopening continues at the first unlabeled photo.

**Test directories:**
- `tests/fixtures/images/` — committed basic images for unit tests (CI, contributors)
- `.local-photos/` — gitignored directory for real photo testing and model training (never committed)
- `.local-photos/benchmark/blurry/` and `../sharp/` — several hand-picked photos for blur accuracy checks. These are local test photos for development and testing. Do not commit this directory to the repository.

## 🛠 Tech Stack
- **Core:** Python 3.12+ (OpenCV, NumPy, ONNX Runtime)
- **Database:** SQLite (One database per project/folder)
- **Frontends:** 
  - macOS: SwiftUI (Native)
  - Windows: .NET 8 / WinUI 3 (Native)
- **Communication:** 
  - **CLI-First**: The UI communicates with the core via a high-performance CLI and shared SQLite database.
  - Later: JSON-RPC?
  

## 🚀 Roadmap
- [x] **Sprint 1 (Core Analyzer - Foundation):** Robust CLI, SQLite persistence, thumbnails, technical metrics (blur/brightness/contrast), and pHash near-duplicate grouping (visual, not time-based).
- [ ] **Sprint 2 (Filtering & Labeling):** Local CLIP embeddings via ONNX, content labeling (`people`, `screenshot`, `document`, `nature`, `other`), user label overrides, and `phaicull export` (`copy`/`link`).
- [ ] **Sprint 3 (Smart Perception & Heuristic Culling):** ONNX face detection & landmarks (subject focus, eyes open, smile) and deterministic "Best-Of" keeper selection.
- [ ] **Sprint 4 (Brain Training & Experimentation):** Pairwise learning-to-rank and aesthetic scoring on cached SQLite features/embeddings.
- [ ] **Sprint 5 (Native UI):** Initial release of macOS (SwiftUI) and Windows (.NET) grid views.
- [ ] **Sprint 6 (Refinement & Active Learning):** `export --mode move`, RAW support, and user-driven personalization from local "Keep" overrides.

## ⚖️ License
MIT License - Open Source and free forever.

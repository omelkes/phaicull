# PLAN — Sprint 2: Filtering & Labeling (Find the Family Photos)

**Status:** In progress  
**Branch:** `sprint2-filtering-labeling`  
**Date:** 2026-10-28  
**TODO:** Sprint 2 (`TODO.md`)

---

## Product Intent

A phone camera roll is not a photo album. Next to hundreds of photos of the
children it holds shopping lists, receipts, screenshots, whiteboards, parking
spots, nature and random shots. Before anyone culls, they want to answer a
simpler question: **"show me only the photos of my family"** — and then work
with that set (copy it, link it, cull it).

Sprint 1 measures *how good* a photo is. Sprint 2 decides *what* a photo is.
Every later sprint benefits:

- Sprint 3 (Smart Perception) is intended to run face analysis and keeper
  selection on `people` photos instead of on receipts and screenshots. Confirm
  when that plan is reopened (see its open questions).
- Sprint 4 (Brain Training) gets the CLIP embeddings and a labeled real-photo
  set for free.
- Sprint 5 (Native UI) gets a "Family" filter backed by the DB.

## Sprint Goal

> From a 1,000-photo phone camera roll, `phaicull scan` labels every photo
> (`people`, `screenshot`, `document`, `nature`, `other`) in **≤ 15 minutes
> of machine time**, fully offline, with **`people` recall ≥ 95%** and
> **precision ≥ 90%** on a hand-sorted real-photo set. Labels live in the
> project DB, user corrections survive rescans, and `phaicull export` copies
> or links photos by label. Moving files is Sprint 6.

Notes on the goal:

- **Time is machine time** (scan + label, cold start, on the Sprint 1
  verification machine, 6 CPUs). Sprint 1 decoded 1,000 × 12 MP in 168 s;
  CLIP ViT-B/32 adds roughly 30–80 ms per image per core, so the expected
  result is ~3–5 min. 15 min is the ceiling for slower laptops; record the
  real number.
- **Recall matters more than precision.** A family photo missed from the
  export is worse than a receipt included in it. Classification thresholds
  favor `people`. Uncertain photos become `other`, so a weak score cannot
  spend the precision budget.
- **"Family" = photos with people in this sprint.** Recognizing *which*
  people (face clustering + naming) is a separate follow-up, not part of this
  goal.
- **Only `people` is gated.** `screenshot`, `document`, `nature`, and `other`
  are reported (confusion matrix) and are valid export filters. A weak
  document-vs-screenshot split does not fail the sprint.
- **Labeling runs by default once the weights are on disk.** Missing weights
  leave the Sprint 1 scan unchanged. See the decision below.

---

## Label Taxonomy v1

One **primary label** per file. Fixed and versioned (`label_set = "v1"`),
because labels are a stable contract for the UI and the export command.

| Label | Means | Examples |
|---|---|---|
| `people` | One or more people are a subject of the photo | kids playing, family dinner, selfie, child at the beach |
| `screenshot` | A captured phone/computer screen | app screens, chats, maps, memes saved from apps |
| `document` | Paper or text as the subject | shopping list, receipt, letter, whiteboard, ID, product label |
| `nature` | Landscape, plants, sky, animals without people | sunset, forest, garden, the cat |
| `other` | Everything else | parking spot, car, food, objects |

**Precedence** when several apply: `screenshot` > `people` > `document` >
`nature` > `other`. A screenshot of a chat with a child's photo is a
`screenshot`; a child holding a drawing is `people`; kids on a hike are
`people`, not `nature`.

Open question (decide before S2.6 freezes the prompt list):
- Separate `pets` from `nature`, and/or a `children` secondary tag on `people`. Not in v1 unless the pilot shows the need.
- Screenshots of family moments (e.g., FaceTime video calls with grandparents, or a photo screenshotted from a shared album instead of saved): under strict `screenshot > people`, these land in `screenshot`. Check in the S2.2 pilot how often this happens on a real camera roll and whether visual screenshot confidence vs. people confidence needs a special rule.

---

## Design

### Signals (cheapest first)

1. **Metadata hints (no model):** missing camera EXIF (`Make`/`Model`), PNG
   container, pixel size equal to a common screen resolution or aspect ratio,
   file name like `Screenshot_*` / `Screen Shot *`. These are hints that raise
   or lower the `screenshot` probability, never a label on their own (messaging
   apps like WhatsApp/Signal strip EXIF from real family photos too).
   **Visual floor rule:** non-filename metadata hints (missing EXIF, aspect
   ratio) may only boost `screenshot` when CLIP's visual `screenshot`
   similarity is already above a minimum floor, so stripped-EXIF family photos
   are never flipped from `people` to `screenshot` by metadata alone.
2. **CLIP zero-shot (one model):** the image embedding is compared against
   **precomputed text-prompt embeddings** per label (prompt ensembles such as
   "a photo of a child", "a family photo", "a screenshot of a phone app",
   "a photo of a receipt", "a landscape photo"). Text embeddings are generated
   once at development time and shipped as a small file next to the model, so
   **no text encoder runs at scan time**.
3. **Face detection (optional booster, only if the pilot gate fails):** if the
   S2.2 pilot cannot get `people` recall plausibly near 95% (small children,
   far away, back of head), add `cv2.FaceDetectorYN` (YuNet, already in
   `opencv-python-headless`) as an extra `people` signal before S2.3.
   Otherwise faces stay in Sprint 3. YuNet is a box detector. It is not the
   landmark model Sprint 3 needs for eyes and smile.

### Where things run

- **Brawn (worker):** compute the L2-normalized embedding on the
  already-decoded array (decode once, DEC-007) and return it on `FileResult`.
  This is not a `BaseAnalyzer`: the result is a vector, not a scalar metric.
  Metadata hints are scalar analyzers, read from the file name and EXIF in
  the worker. They do not read the parent directory. EXIF comes from the
  loader, which already opens it for auto-orientation (`core/utils/exif.py`);
  the hints must not re-open the file. The loader exposes the few tags needed
  (`Make`, `Model`, container format) next to the decoded array.
- **Pure classification helper (`core/labeling/classifier.py`):** the scoring
  rule `classify_label(embedding, hints, thresholds)` that compares the image
  embedding against the tiny (~10 KB) precomputed prompt embeddings and applies
  hints, thresholds, and precedence is a **pure, stateless function** (numpy
  only, no DB access).
  - In **Sprint 2**, **Brain** calls this function (after metrics and
    embeddings are committed) to write `model` labels in one transaction.
- **When the labeler runs (same rules as grouping):** at the end of
  `run_scan`, after `regroup`. It relabels **every** file in the project DB
  that has an embedding for the current `model_id`, not only this scan's
  files, so a threshold change in config takes effect on the next scan. It is
  skipped on Ctrl+C. If it fails, the transaction rolls back, previous labels
  stay, and scan metrics and embeddings are kept.
- **Prompt embeddings are tied to the model.** The shipped text-embedding
  file records the `model_id` and the SHA-256 of the visual ONNX it was built
  for, plus `label_set`. If they do not match the loaded model, the labeler
  writes nothing and logs one WARNING (no silent nonsense labels).
  - In **Sprint 3**, **Brawn** can call this exact same function right after
    computing the CLIP embedding inside `process_file` (combined with any
    existing `source='user'` label passed from Brain) so the worker immediately
    knows whether the decoded `img` in memory is `people` before running face
    detection and landmarks—preserving single-decode (`DEC-007`).

### Model choice (decision needed in S2.2)

```
Decision (proposed): OpenAI CLIP ViT-B/32 visual encoder, exported to ONNX
  (fp16 or int8-quantized), 512-d embeddings.
Alternatives:
  A) MobileCLIP-S0 — faster/smaller, but Apple model licence must be checked
     against MIT, and no aesthetic head exists for its embedding space.
  B) ViT-L/14 — better accuracy, but ~0.5–1 s/image on CPU and ~1 GB in each
     worker; breaks the time budget.
Rationale: MIT licence, well-known zero-shot quality on "screenshot / document /
  people / landscape", and a LAION aesthetic head (V1 linear) exists for
  ViT-B/32 512-d embeddings, which keeps Sprint 4 Experiment A possible.
```

Memory: every worker holds its own model session. Measure RSS per worker in
S2.2; if `workers × model` is too large, cap workers for the CLIP stage
(config) rather than shrink the model.

### Pilot gate (S2.2, before migration 005)

Label about **100** real phone photos in `.local-photos/labeling-pilot/` with
`scripts/label_photos.py` (stored at `.local-photos/labeling-pilot/phaicull/labels.json`),
with at least ~40 `people`/`family` shots that include small, far, and
back-of-head children. `sprint2_label_for` maps each reviewed photo's multi-label
tags (`Content`: `people`, `screenshot`, `document`, `nature`, `animal`, `other`;
`Who`: `family`; `Technical`: `excellent` | `iffy`, `blurry`, `noisy`, `dark`, `overexposed`, `bad_framing`; `Moment`: `happy`,
`lovely`, `great_moment`, `eyes_closed`, `awkward`, `bad_moment`; `Verdict`: `good` or `bad`; `Source`: `ai_made`)
to Sprint 2's v1 label by the precedence table (`screenshot` > `people`/`family` >
`document` > `nature`/`animal` > `other`), so the same labeled folder also serves
later quality/defect and family-vs-friends checks without moving files into
subfolders. Run the candidate ONNX model on them and record:

- `people` recall and precision at a recall-biased threshold
- per-image latency and RSS per worker on 12 MP photos
- the confusion matrix for the other labels (informational)

**Gate:** if `people` recall is still well short of 95% after that sweep
(guidance: under ~85% on this pilot), stop. Either add the YuNet `people`
booster in this sprint, or revise the numeric goal, and do that **before
S2.3**. Schema, CLI, and export wait until the embedding has a plausible
path to the goal.

The pilot lives in its own folder, `.local-photos/labeling-pilot/`, and its
photos must **not** appear in `.local-photos/labeling/`. S2.7 tunes thresholds
on the pilot, so scoring the same photos in S2.10 would inflate recall.
`verify_sprint2.py` refuses to run (exit 2) if a pilot file (same
`content_hash`) is also in the verification set. Ground truth lives in
`<folder>/phaicull/labels.json` (which `discover_files` skips), never in parent
folder names.

With ~40 `people` photos, one photo moves pilot recall by 2.5%. Pilot numbers
are a go/no-go signal, not the measured result.

### S2.2 tooling (2026-11-01; pilot run and DEC still pending)

- **Weights:** `scripts/fetch_models.py` pins Hugging Face `Xenova/clip-vit-base-patch32`
  (MIT, ONNX export of `openai/clip-vit-base-patch32`) at revision `6b7c523`, size + SHA-256
  per file. Visual candidates: `clip_visual.onnx` (fp32, 352 MB) and `clip_visual_int8.onnx`
  (89 MB), both `pixel_values [N,3,224,224]` → `image_embeds [N,512]`. `--text` adds the text
  encoder and tokenizer files, needed only to rebuild the prompt file.
- **Prompt embeddings:** `PROMPTS_V1` in `core/labeling/prompts.py` (38 prompts, all five
  labels, including `other` so document/nature have a real runner-up). Built by
  `scripts/build_prompt_embeddings.py` into the committed
  `core/labeling/clip_vit_b32_prompts_v1.json` (float32 base64, `model_id`, `label_set`,
  `text_sha256`, and a **list** of `visual_sha256`, because fp32 and int8 share one text
  space). The tokenizer is a pure-Python CLIP BPE port; it matched HF `tokenizers` on all
  prompts plus punctuation/digit cases (one-off `uv run --with tokenizers` check). It can be
  swapped for `tokenizers` behind `ClipTokenizer.encode` if prompts ever need it.
- **Preprocessing:** `core/inference/clip.py` (`preprocess`, `embed_image`), shared by the
  pilot and S2.4 so the pilot measures the production path. `center_crop` crops the centre
  square before resizing (no huge intermediate on extreme aspect ratios); `pad` letterboxes
  with the CLIP mean colour. `INTER_AREA` downscale instead of PIL bicubic: small numeric
  difference from the HF processor, accepted because the pilot measures the real output.
- **Pilot runner:** `scripts/pilot_sprint2.py` runs each variant in a fresh one-worker
  process (peak RSS = one scan worker) and sweeps `people` on two scores: `absolute`
  (people ensemble similarity) and `margin` (people minus best other label). The gate passes
  if any variant × mode × score reaches 85% recall at 90% precision. JSON report goes to
  `.local-photos/labeling-pilot.report.json`.
- **First measurements** (smoke run on 9 photos, WSL, 1 thread per worker; not the pilot):
  fp32 ≈ 175 ms/image, peak RSS ≈ 810 MB per worker; int8 ≈ 130 ms/image, ≈ 410–430 MB.
  Latency fits the budget either way (≈ 30 s per 1,000 photos on 6 workers). fp32 memory is
  ≈ 4.9 GB on 6 workers, so int8 wins unless the pilot shows a real recall loss.
  The smoke run also showed the `absolute` people threshold missing photos that argmax got
  right, which is why `margin` is reported.

The pilot also checks **CLIP's center crop**. Standard preprocessing resizes
the short side to 224 px and crops the center, so tall phone portraits and
long screenshots lose their top and bottom. If pilot `people` misses are
people at the frame edge, try padding to square instead of cropping, and
keep whichever wins on the pilot.

### When labeling runs

```
Decision (proposed): labeling follows `heavy_features_enabled`, and the
  default of that flag changes from false to true.
  Weights present + flag true → CLIP + model labels.
  Weights missing → analyzers return None, labeler writes nothing, one WARNING.
  Flag false → Sprint 1 scan, even if the files are on disk (explicit opt-out).
Alternatives:
  A) Leave the default false. A normal `phaicull scan` would miss the sprint
     goal unless every run passes the flag.
  B) Ignore the flag and key only off file presence. Then a machine that has
     the weights cannot run a Sprint 1 scan.
Rationale: The flag was a placeholder while no heavy analyzer existed.
  Default-on with a missing-file no-op keeps CI and fresh clones on the
  Sprint 1 path. Verification uses the default (flag on, weights present).
```

Both defaults change together in S2.1: `Config.heavy_features_enabled` in
`core/config.py` **and** `phaicull.toml.example`, which sets
`heavy_features_enabled = false` explicitly today (copying it would silently
opt out). An existing user `phaicull.toml` that says `false` keeps `false`;
that is the explicit opt-out working as designed, and the scan logs one INFO
line saying labeling is disabled by config.

### Uncertainty bucket

```
Decision (proposed): softmax does not pick the label.
  Prompt similarities are not calibrated probabilities.
  Compute one score per label (prompt-ensemble similarity, then hint
  adjustments for `screenshot`), then decide in this fixed order — the first
  rule that matches wins:
    1. `screenshot` if its score ≥ `screenshot_min`.
    2. `people` if its score ≥ `people_min` (recall-biased).
    3. The best of `document` / `nature` if its score ≥ `label_min` and it
       leads the runner-up by `label_margin`.
    4. Else `other`.
  This order is the precedence table: a screenshot that also shows people is
  `screenshot`; kids on a hike are `people`. Threshold values are set in
  S2.7, not in the first labeler commit.
Alternatives:
  A) Argmax / softmax. Every photo gets a confident label, and low-similarity
     junk lands in `people` or `nature`.
  B) People vs rest only. Simpler, and it drops screenshot / document / nature
     as export filters. Those labels stay in v1; they are not in the pass gate.
Rationale: `other` is the uncertainty bucket. That is what makes 90% people
  precision reachable. Frozen thresholds live in config after S2.7.
```

### Storage (migration 005, additive)

```
Decision (proposed): two new tables instead of overloading `metrics`.
  embeddings(file_id PK/FK, model_id TEXT, dim INTEGER, vector BLOB float32)
  labels(file_id FK, label TEXT, source TEXT CHECK IN ('model','user'),
         confidence REAL NULL, label_set TEXT, model_id TEXT NULL,
         content_hash TEXT, updated_at, PRIMARY KEY (file_id, source))
Alternatives:
  A) Embedding as base64 in metrics.value_text — ~1.4 KB text per row,
     no model id, slow to load 1,000 × 512 floats.
  B) Label as a `category` metric — no place for source (model vs user),
     so a rescan would overwrite the user's correction.
Rationale: Effective label = user label if present, else model label. Rescans
  only rewrite `source='model'` rows. Embeddings carry model_id so a model
  change can be detected and recomputed.
  float32, not float16: Sprint 3 classifies in Brawn on the fresh float32
  vector, Sprint 2 classifies in Brain on the stored one. float16 rounding
  could give a borderline photo two different labels. float32 costs ~2 KB
  per photo (~2 MB per 1,000).
```

**Unlabeled is not `other`.** A file without an embedding (weights missing,
flag off, `load_failed`, `skipped_invalid_mime`) gets **no** `model` label
row. `other` means "the model looked and was not sure". `label list` shows
unlabeled files as their own count, and `export --label other` never includes
them.

**Replaced files:** a user label describes a picture, not a file name. The
`labels` row also stores the `content_hash` it was set on. If a rescan finds
the same path with a different `content_hash`, the user label is dropped
(logged at INFO) and the model label applies. An unchanged hash keeps it.

```
Decision (proposed): embeddings do not go through `metrics.value_text`, and
  `AnalyzerResult` stays scalar (`value_real` / `value_text`).
  The worker `FileResult` gains an optional embedding payload (vector,
  model_id, dim). The pipeline writes the `embeddings` table. The labeler
  reads that table. Record as DEC-011 with S2.3.
Alternatives:
  A) Optional vector field on `AnalyzerResult`. That contract maps 1:1 onto
     `metrics` today; a vector field would be a stable-API change for every
     analyzer.
  B) Base64 float16 in `value_text`. Rejected in the storage decision above.
Rationale: CLIP is not a scalar metric. `FileResult` is internal to the
  scanner. The metrics contract and the analyzer contract stay as they are.
```

### CLI (new commands — Stable API, needs approval)

```
phaicull scan <folder>                       # labels when the flag is on and weights exist
phaicull label list <folder> [--label people] [--source model|user]
phaicull label set <folder> <file>... --label people|screenshot|document|nature|other
phaicull label clear <folder> <file>...      # remove user override
phaicull export <folder> --label people --to <dest>
                [--mode copy|link] [--dry-run]
```

- **DB is the source of truth.** Symlink folders are an optional *view*
  produced by `export --mode link`; deleting a link does not change a label.
- **Export in this sprint is `copy` (default) and `link`.** `move` is Sprint 6.
  Moving a file rewrites or deletes `files` rows and meets the open bug that
  rescans keep rows for files no longer on disk. Reviewing labels does not
  need that.
- **Export safety:**
  - Never overwrite: name collisions get a numeric suffix.
  - Preserve timestamps and metadata (`shutil.copy2`); keep relative
    sub-folders from the scan root.
  - Refuse a destination equal to, or inside, the scan root (including the
    project's own `phaicull/` folder). Otherwise the next scan finds the
    copies, labels them again and groups them as near-duplicates of the
    originals.
  - Skip files whose DB row exists but which are no longer on disk (open
    stale-row bug): one WARNING each, counted as `missing` in the export
    summary. The export does not abort halfway.
  - `--dry-run` prints the full plan and changes nothing.
  - `link`: symlinks on macOS/Linux. On Windows symlinks need Developer Mode
    or admin; there `link` fails with a clear message (no silent copy).
- **Correcting labels before the native UI exists:** `label set` by file
  reference, plus `export --mode link` into per-label folders so the user can
  *look* at what each label contains in the file browser. A visual review
  tool is out of scope (Sprint 5 UI).
  - **Ergonomic `<file>` resolution in `label set|clear`:** `<file>` accepts:
    1. A path inside `<folder>` (relative to `<folder>`, relative to cwd, or absolute),
    2. A symlink path inside an exported folder created by `export --mode link`
       (resolved via `Path.resolve()` back to the canonical source file in `<folder>`), or
    3. A bare filename (e.g. `IMG_1042.JPG`) when it matches a single row in the
       project DB (if ambiguous across subfolders, fail with a clear message listing
       the matching relative paths).

### JSON

`files[].label` (`{ "label": "people", "source": "model", "confidence": 0.93 }`)
and `summary.labels` (counts per label) are added as **optional** fields of
`json_contract_scan_v1` — only if `--json` exists by then; otherwise noted in
the contract for the Sprint 3 `--json` task.

---

## Verification (`scripts/verify_sprint2.py`)

Ground truth uses `scripts/label_photos.py`, writing `.local-photos/labeling/phaicull/labels.json`
(gitignored):

```
.local-photos/labeling/                   # ~1,000 real phone photos in any folder layout
.local-photos/labeling/phaicull/labels.json
```

~1,000 real phone photos in total, labeled once by hand with `scripts/label_photos.py`.
`sprint2_label_for` derives each reviewed photo's Sprint 2 v1 truth label using the
precedence table above (`screenshot` > `people`/`family` > `document` >
`nature`/`animal` > `other`). A photo tagged `["screenshot", "people", "family"]`
is truth `screenshot`, while preserving the `family` and defect tags for later sprints.

Label the truth set **before** looking at model output (expect 1–2 hours).
Correcting the model's guesses instead biases the truth toward the model and
inflates recall.

The script scans `.local-photos/labeling/` directly (since truth is in
`phaicull/labels.json`, not in parent directory names) and scores the model
labels read from `phaicull.db`. Then check:

| Check | Pass rule |
|---|---|
| Time | Scan + label of 1,000 photos ≤ 15 min (record CPU count and real time) |
| `people` recall | ≥ 95% |
| `people` precision | ≥ 90% |
| Other labels | Report per-label precision/recall + confusion matrix (informational; not gated) |
| Determinism | Two scans give identical labels |
| User override | A `label set` correction survives a rescan |
| Export | `--dry-run` changes nothing; `copy` result count equals the effective label count |
| Default path | The run uses default config (`heavy_features_enabled` true) and the fetched weights |
| Pilot isolation | No pilot photo (by `content_hash`) is in the verification set; otherwise exit 2 |

Exit codes as in Sprint 1: 0 pass, 1 check failed, 2 could not run.

---

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Small / far / back-of-head children missed | Recall-biased thresholds; prompt ensembles for "child playing", "people from behind". If the S2.2 pilot is still well short of 95% recall, add the YuNet booster before S2.3. |
| Photos of photos, posters, dolls, TV screens labeled `people` | Acceptable within 90% precision; report in confusion matrix. |
| Real photos from messaging apps have no EXIF → look like screenshots | Metadata is only a hint and is gated by a visual `screenshot` similarity floor; missing EXIF alone cannot override `people`. |
| `copy` / `link` overwrites or escapes the dest | `copy` default, `--dry-run`, never overwrite, dest checks. Tests on temp dirs, including collisions. `move` is Sprint 6. |
| CLIP memory × worker count | Measure in S2.2; cap CLIP workers via config. |
| Pilot recall is far from 95% | S2.2 gate: YuNet booster or a revised goal before S2.3. Do not discover this at S2.10. |
| Rescans recompute CLIP for unchanged files | Accepted for the initial 1,000-photo gate, but note that `verify_sprint2.py` and `verify_sprint3.py` run multiple scans. Skipping Brawn decode + ONNX when `(content_hash, model_id)` is unchanged in SQLite is the first performance follow-up before Sprint 3 adds face models. |
| Model licence / weights in git | Licence checked and recorded in S2.2; `.models/` stays gitignored; `scripts/fetch_models.py` is a developer-only setup step with SHA-256 check. `phaicull scan` never touches the network. |
| Unit tests need real photos | CI uses a tiny synthetic ONNX graph + fake embeddings for labeler logic; real accuracy is measured only by `verify_sprint2.py` on local photos. |
| Biometric data | Not created in this sprint (no face embeddings). Identity clustering gets its own plan and privacy note. |

---

## Atomic Tasks (Implementation Order — One Commit Each)

- [x] **S2.1 — ONNX Runtime & Model Config:** Add `onnxruntime` (needs approval: new dependency, offline-only); `ModelsConfig` in `core/config.py`; worker-cached `core/inference/session.py` (`intra_op_num_threads=1`, missing model → `None` + one WARNING). Default `heavy_features_enabled` to true in both `core/config.py` and `phaicull.toml.example` (false remains the opt-out). Tests with a tiny synthetic `.onnx` graph.
- [ ] **S2.2 — CLIP Model Selection, Fetch Script & Pilot Gate:** (tooling done 2026-11-01, see "S2.2 tooling"; pilot run, gate and DEC wait for the hand-labeled pilot photos) Decide model (licence, speed, RSS per worker on 12 MP photos). `scripts/fetch_models.py` with SHA-256. Precompute prompt text embeddings into a shipped file stamped with `model_id`, visual-model SHA-256 and `label_set`. Pilot also compares center crop vs. pad-to-square. Run the ~100-photo pilot (`.local-photos/labeling-pilot/`, disjoint from the verification set) and apply the gate (YuNet booster or a revised goal before S2.3). Record DEC.
- [ ] **S2.3 — Migration 005 + DAO:** `embeddings` and `labels` tables, DAO methods (upsert model label, set/clear user label, effective label query, list by label, drop user labels whose `content_hash` no longer matches). Contract doc `docs/labels.md`. `FileResult` embedding payload; `AnalyzerResult` stays scalar (DEC-011).
- [ ] **S2.4 — CLIP embedding in the worker:** Preprocess decoded BGR array (224 px, crop mode chosen in S2.2, CLIP normalization), run ONNX, L2-normalize (float32), return the payload on `FileResult`, persist via DAO into `embeddings`. 4-category tests. (Not a scalar `AnalyzerResult`.) Brain checks the model file once before dispatch and passes `enabled=False` to workers when it is missing, so a scan logs one warning, not one per worker process.
- [ ] **S2.5 — Metadata Hints:** Screenshot hints (camera EXIF present, PNG, screen-size match, file-name pattern) as analyzer metrics. Hints read the file name and the EXIF tags the loader already extracted (no second file open), not the parent directory. 4-category tests.
- [ ] **S2.6 — Labeler (`core/labeling/`):** Pure `classify_label(embedding, hints, thresholds)` function (reusable in Brawn for Sprint 3 single-pass face gating) + Brain DB pass that writes `model` labels in one transaction after scan; visual floor on metadata hints; fixed decision order screenshot → people → document/nature → `other` (`screenshot_min` / `people_min` / `label_min` / `label_margin`, values injected from config); never touches `user` labels; deterministic; runs after `regroup` over the whole DB, skipped on Ctrl+C, rollback on failure; refuses a prompt file whose `model_id`/SHA-256 does not match; no label row for files without an embedding. Unit tests on fake embeddings, including fall-through to `other`, stripped-EXIF `people` protection, unlabeled ≠ `other`, and prompt/model mismatch.
- [ ] **S2.7 — Threshold Calibration:** Sweep the four thresholds (plus visual screenshot floor for hints) on the pilot set only, maximizing `people` recall with precision and the other labels as constraints (five knobs on ~100 photos overfit easily; expect the 1,000-photo run to score a bit lower); freeze the recall-biased values in config; record the pilot confusion matrix in this plan. Mechanism stays in S2.6.
- [ ] **S2.8 — CLI `phaicull label list|set|clear`:** Rich table of counts and files; user overrides; smart `<file>` resolution (relative/absolute path, exported symlink via `Path.resolve()`, or unique bare filename). CLI tests.
- [ ] **S2.9 — CLI `phaicull export`:** `copy|link`, `--dry-run`, collision handling, refuse a destination inside the scan root, skip missing-on-disk files with a `missing` count, Windows link message. Tests on temp dirs. No `move`.
- [ ] **S2.10 — Sprint 2 Verification:** `scripts/verify_sprint2.py` against `.local-photos/labeling/` (`phaicull/labels.json`; exit 2 if any pilot photo is present); record results in this plan; README update.

## Out of Scope

- Recognizing specific family members (face clustering + naming) — follow-up plan.
- Visual review UI — Sprint 5.
- Face quality, eyes, smile, keepers — Sprint 3.
- Custom user prompts / user-defined labels (would need the CLIP text encoder at runtime).
- `export --mode move`, including `files.file_path` updates and deleting rows when a file leaves the scan root — Sprint 6. That work also meets the open "rows for files no longer on disk" bug.
- Skipping CLIP on rescans when `content_hash` and `model_id` are unchanged. Accepted cost for initial S2 delivery at 1,000 photos; recommended before Sprint 3 adds face/landmark ONNX passes (since verification runs multiple rescans).

## Docs describing the old order

- `README.md` — updated 2026-10-28 to reflect Sprint 2 (Filtering & Labeling), Sprint 3 (Faces & Heuristic Culling), Sprint 4 (Brain Training), and unified ONNX Runtime.
- `docs/grouping.md`, `docs/plan/sprint1-grouping.md`, `docs/plan/sprint1-verification.md`, and `docs/decisions.md` DEC-009 — still refer to activity grouping or blur follow-up as "Sprint 2". Update `docs/grouping.md` when Sprint 3 is reopened and Q1 is decided.

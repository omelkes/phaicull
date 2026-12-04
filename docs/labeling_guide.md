# Labeling Guide

How to hand-label photos with `scripts/label_photos.py`. These labels are the ground truth
for every sprint: the Sprint 2 pilot and verification (`people` vs `screenshot` vs …), the
Sprint 3 technical scoring (blur, exposure, eyes) and the Sprint 4 learned keeper scorer.
A label is only useful if the same photo would get the same label next week, so follow the
rules below even when your gut says otherwise.

Everything runs offline. The tool reads photos and writes one JSON file; nothing leaves the
machine.

## Run

```bash
uv run python scripts/label_photos.py <folder>
```

Labels go to `<folder>/phaicull/labels.json` (the scanner never sees it). Every key press is
saved immediately; reopening the tool continues at the first unlabeled photo.

| Key | Action |
|---|---|
| Underlined letter, or the letter in brackets (`bad_framing (V)`) | Toggle that tag (Caps Lock does not matter) |
| `→` / `Space` / `Enter` | Done, next photo |
| `←` | Back |
| `U` | Jump to the next unlabeled photo |
| `Delete` / `Backspace` | Exclude the photo from the dataset (see below) |
| `Q` / `Esc` | Quit |

A photo counts as **reviewed** as soon as you leave it with `→`, even with no tags at all.

## The tag groups

Tags from different groups combine freely. Inside a group, some tags contradict each other;
the tool clears the other one for you.

### Content — what is in the photo (pick at least one)

| Tag | Key | Means |
|---|---|---|
| `people` | `P` | One or more people are a **subject** of the photo |
| `screenshot` | `S` | A captured phone or computer screen |
| `document` | `D` | Paper or text is the subject: receipt, letter, whiteboard, label |
| `nature` | `N` | Landscape, plants, sky, without people |
| `animal` | `M` | An animal is the subject (pets, zoo) |
| `other` | `O` | None of the above: food, car, objects, parking spot |

Rules:

- **Always set a Content tag.** A photo with only quality tags counts as `other` in the
  Sprint 2 checks.
- **`people` includes the hard cases:** small or far-away children, backs of heads, a hand
  or feet of your child in frame as the subject. These are exactly what the model misses.
- **Strangers in the background are not `people`** if nobody would say the photo is "of"
  them (a street with tourists far away is `other` or `nature`).
- **Several Content tags are fine** (kids on a hike = `people` + `nature`). Sprint 2 picks one
  by precedence: `screenshot` > `people` > `document` > `nature`/`animal` > `other`. A chat
  screenshot showing your child is `screenshot` (+ `people` if you like).

### Who

| Tag | Key | Means |
|---|---|---|
| `family` | `F` | Your family or children are in the photo (sets `people` automatically) |

People who are not family (friends, colleagues) get `people` without `family`.

### Technical — how the camera did (ignore emotion here)

| Tag | Key | Means |
|---|---|---|
| `excellent` | `X` | Technically outstanding: subject tack-sharp, well exposed, clean. Rare |
| `iffy` | `Y` | Not quite OK, but no single clear defect: a bit soft, flat, slightly noisy |
| `blurry` | `B` | The **subject** is out of focus or motion-blurred |
| `noisy` | `I` | Visible grain, coloured dots, blocky compression artifacts |
| `dark` | `K` | Underexposed: the subject is hard to see |
| `overexposed` | `E` | Blown-out highlights, washed-out subject |
| `bad_framing` | `V` | The subject is cut off (only legs, half a head), badly tilted, or lost in a corner |

No technical tag means **technically fine**, which should be most photos.

Rules:

- **Judge the subject, not the background.** A sharp child in front of a soft background is
  not `blurry`; often that background blur is wanted.
- **`excellent` clears `iffy` and all defects** (they contradict it). `iffy` may be combined
  with a defect to say which mild issue it is.
- **`bad_framing` is about the subject being cut or lost, not artistic crops.** A sharp photo
  of only your child's legs is `bad_framing`; a deliberate close-up of hands or feet is not.
  A slightly tilted horizon is `iffy` at most.
- **When unsure between nothing and `iffy`, choose nothing.** When unsure between `iffy` and
  a defect, choose the defect.

### Moment — the human side (ignore camera quality here)

| Tag | Key | Means |
|---|---|---|
| `happy` | `H` | Clearly happy faces: laughing, big smile |
| `lovely` | `L` | Gives you a warm feeling; the photo you would show grandparents |
| `great_moment` | `R` | Timing is perfect: the jump, the first step, the candle being blown out |
| `eyes_closed` | `C` | The main person blinked or has half-closed eyes |
| `awkward` | `W` | The person looks off: odd expression, mid-word face, unflattering pose |
| `bad_moment` | `T` | Timing is wrong: just missed it, someone walks into frame, a back turned at the key moment |

Rules:

- **`awkward` is about the person, `bad_moment` about the timing.**
- Use `eyes_closed` instead of `awkward` when the blink is the problem.
- Moment tags are optional. A photo with no moment tag is simply unremarkable.
- Positive and negative moment tags may coexist (a lovely scene where one child blinked).

### Verdict — would you keep it?

| Tag | Key | Means |
|---|---|---|
| `good` | `G` | Keep it; one of the photos worth having |
| `bad` | `A` | Delete it |

At most one. **No verdict means an ordinary photo** you would neither miss nor delete.

The Verdict is your overall judgement and may overrule the other groups. This is the most
important thing for the future keeper scorer to learn:

- Blurry child with a lovely smile, and you would keep it: `blurry` + `lovely` + `good`.
- Technically excellent but awkward and you would delete it: `excellent` + `awkward` + `bad`.

### Source — is it a real camera photo?

| Tag | Key | Means |
|---|---|---|
| `ai_made` | `Z` | Generated by AI, or reworked with AI: replaced background, removed or added people, AI "enhance", face retouch, style filter that redraws the image |

No tag means a real camera photo. Ordinary edits (crop, rotate, brightness, a normal colour
filter, the phone's automatic HDR/night mode) are **not** `ai_made`.

Rules:

- **Tag everything else as you see it.** An AI image of a child at the beach is still
  `people` (+ `family` if it shows your family) and gets technical, moment and verdict tags
  like any other photo; `ai_made` is added on top.
- **When you cannot tell, leave it off.** Only tag what you know or clearly see was AI-made.

## Excluding a photo

`Delete` or `Backspace` removes a photo from the dataset: private photos, photos you do not
want in the test set, accidental shots of nothing. The file is **moved, never deleted**, to
`<folder>/phaicull/excluded/` (same relative path; existing files are never overwritten), and
its labels are removed. The scanner and the labeler both skip that folder.

To undo, move the file back by hand and label it again.

## Examples

| Photo | Tags |
|---|---|
| Your daughter laughing, sharp, nice light | `people` `family` `happy` `lovely` `good` (+ `excellent` if it really stands out) |
| Same scene, she moved, slightly soft but the laugh is great | `people` `family` `blurry` `happy` `great_moment` `good` |
| Burst frame where she is mid-blink | `people` `family` `eyes_closed` `bad` |
| Ordinary snapshot of kids at the table, fine but nothing special | `people` `family` |
| Dark restaurant photo, grainy, faces barely visible | `people` `dark` `noisy` `bad` |
| Screenshot of a map | `screenshot` |
| Receipt for warranty | `document` |
| Sunset, a little flat | `nature` `iffy` |
| Sharp, well lit, but only the legs of your son are in frame | `people` `family` `bad_framing` `bad` |
| Family photo where an AI tool removed a stranger from the background | `people` `family` `good` `ai_made` |
| AI-generated cartoon of your kids | `people` `family` `ai_made` |

## Dataset rules

- **Pilot and verification sets never share photos.** The pilot (threshold tuning) and
  `.local-photos/labeling/` (the Sprint 2 success check) must be different photos; the check
  refuses to run on overlap.
- **Mix the content.** A set that is almost all `people` cannot measure precision. Include
  screenshots, documents, nature and "other" in roughly real camera-roll proportions.
- **Label in one sitting per batch if you can,** and go back over the first few photos at
  the end: your standard drifts during the first dozens.
- **Never tune on the verification set.** Look at its results, not at individual photos, until
  the sprint is closed.

## File format

`<folder>/phaicull/labels.json`, version 1:

```json
{
  "version": 1,
  "label_set": ["people", "...", "bad"],
  "photos": {"sub/IMG_0001.jpg": ["people", "family", "lovely", "good"], "IMG_0002.jpg": []}
}
```

Keys are POSIX paths relative to the folder. `[]` = reviewed, no tags; a photo missing from
`photos` is not reviewed yet. Older files gain new tags automatically when opened. Code:
`core/labeling/ground_truth.py` (tag lists, `CONFLICTING_LABELS`, `sprint2_label_for`).

# 07 — Body: InBody, Weight, Check-in Photos

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D9, D16, D19, FR-B*), `01 §8.1–§8.3`, `02 §5.11–§5.12`,
`06 §3` (what InBody data feeds).

---

## WHY THIS FILE EXISTS

"Upload your InBody, get a plan" is the product's clearest pitch (`00 §3`). Progress photos
are what keep people going. Both deal with the most sensitive data in the product:
body-composition numbers and pictures of people's bodies. This file specifies how InBody
sheets are read accurately, how weight is turned into a trend, and how body photos are
captured consistently, kept safe, stored privately and compared. It also sets the
evidence that phase-2 body measurements must meet before they can ship.

## WHAT PROBLEM IT SOLVES

- **InBody sheets can't be read reliably by pattern-matching.** There are several sheet
  layouts and two unit systems, and phone photos come with glare and skew.
- **Daily weight swings of 1–2 kg hide the real trend.**
- **The research is clear about what ruins photo comparisons** (`00` research):
  inconsistent angle, distance, pose and lighting.
- **Body photos bring obligations:** nudity, faces and location metadata each create
  legal and safety duties.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| B1 | **InBody sheets are read by Claude Sonnet 5.5 with structured output, checked by deterministic rules, and confirmed by the user** before any value affects a plan. | Accuracy that's verified, not assumed (`02 §5.11`). |
| B2 | **No personal identifiers are extracted from a sheet** (name, ID number, phone, gym), only the measurements, the test date and the device model. The sheet image is deleted 30 days after confirmation unless the user keeps it. | Minimising data. |
| B3 | **The weight trend is an exponentially weighted moving average (EWMA) with α = 0.10 per day**, the same one the adaptive engine uses (`06 §3.6`). | One definition of "trend" everywhere. |
| B4 | **Check-ins in v1 are photos only:** front, side and back, all three required. No numbers (D9). | The main value, with no accuracy risk. |
| B5 | **The user adds each photo by taking it with the phone's camera or picking it from the gallery**, after an instruction screen for that view. The slot the photo goes into names the view; nothing tries to work out front, side or back from the body. **The server checks every photo, once, and a photo that fails any check is not stored:** the app lists every adjustment to make and asks for a retake. *Amended 2026-11-13 (owner), twice: first the on-phone instant check and the facing rules were dropped, and the other checks became advice; later the same day the checks became blocking again, because noisy photos would undermine the phase-2 measurements (§5). The facing rules stay dropped (§4.2 says why).* | People take the photos in whatever way suits them, every stored photo meets the same standard, and no rule that refuses correct photos can block anyone. |
| B6 | **Moderation runs on our own inference service** with a pretrained, open-licence classifier: **`Marqo/nsfw-image-detection-384`** (Apache-2.0, a small ViT through `timm`), used as published, never retrained. The photo never leaves our infrastructure. A photo whose NSFW score reaches `MODERATION_NSFW_MIN` is rejected; sportswear and swimwear must pass (§4.6 sets the threshold). *Amended 2026-11-09: replaces AWS Rekognition; no AWS until the product expands (M7 decision 3).* | No third-party processor sees a body photo, no per-image cost, and no model of our own to train or defend. The price: no vendor's published detection performance to lean on (§4.6 says how detection is evidenced instead). |
| B7 | **Faces are always blurred** in v1, using face detection with a head region from the pose landmarks as a backup. | Privacy, and a leaked photo is far less harmful without a face. |
| B8 | **EXIF metadata is removed and every image re-encoded** (`02 §11`). | Phone photos carry location and device data. |
| B9 | **No body photo ever reaches a language model** (D16). There's no body "score", no rating, and no comparison with an "ideal". | Privacy and wellbeing (`12 §10`). |
| B10 | **Phase-2 measurements and body-fat figures ship only as ranges, and only after the validation gates in §5.4 pass.** | Honesty (`00` research: individual body-fat errors span 12–16 points across commercial apps). |

---

## 2. InBody

### 2.1 What's accepted

- **Input:** a photo (JPEG or PNG, up to 10 MB) or a PDF (up to 5 pages).
  - **The app must offer both.** Photos and screenshots come from the camera or the library
    (built in M7 S7). **PDF exports (LookinBody's PDF, a clinic's emailed PDF) are required and
    not yet built in the app:** they need the system document picker (`expo-document-picker`),
    a native dependency, so they ship with the next development build. The server already
    accepts PDFs. Tracked in `ops/milestones/M7-S7-GATES.md` (G11). *Noted 2026-11-13 (owner).*
- **Printed result sheets from common InBody models:** the 270, 370 series, 570, 770 and
  970. Results exported from the LookinBody app or web (PDF or screenshot) are accepted
  too.
- **Other body-composition reports** (other brands, DEXA) are **not read automatically**
  in P1. The user gets the manual entry form with the same fields.

### 2.2 Extraction (`app/body/inbody/extract.py`, run by the job from `02 §5.11`)

- **Model:** `claude-sonnet-5-5`, `effort: "medium"`, with `client.messages.parse(...)`
  and the schema below. Server-side refusal fallback on (`05` C13).
- **Image:** downscaled to a 2048 px long edge, sent as an image block. A PDF is sent as a
  `document` block.
- **Prompt:** `prompts/inbody_extract_v1.md`, static, cached, and versioned. It instructs
  the model to:
  - copy numbers **exactly as printed**, with their unit;
  - never compute or guess a value;
  - return `null` for anything not visible;
  - **ignore personal identifiers.**

```python
class Field(BaseModel):
    value: float | None
    unit: Literal["kg", "lb", "%", "l", "kcal", "level", "score", "ratio"] | None
    confidence: Literal["high", "medium", "low"]     # legibility of that number

class InBodyExtraction(BaseModel):
    is_inbody_report: bool
    device_model: str | None                          # e.g. "InBody 570"
    test_datetime: str | None                         # as printed, ISO if possible
    weight: Field
    skeletal_muscle_mass: Field
    body_fat_mass: Field
    lean_body_mass: Field                              # "Lean Body Mass" or "Fat Free Mass" as labelled
    percent_body_fat: Field
    total_body_water: Field
    ecw_tbw_ratio: Field
    visceral_fat_level: Field
    bmr: Field
    inbody_score: Field
    segmental_lean: dict[Literal["right_arm","left_arm","trunk","right_leg","left_leg"], Field] | None
    segmental_fat: dict[Literal["right_arm","left_arm","trunk","right_leg","left_leg"], Field] | None
```

### 2.3 Validation rules (`app/body/inbody/validate.py`)

**Before checking:**
- every mass in `lb` is converted to kg (÷ 2.2046);
- `is_inbody_report: false` → the job fails with `INBODY_UNREADABLE` and the quota unit
  is refunded (`02 §5.11`).

| # | Rule | Tolerance | If it fails |
|---|---|---|---|
| I1 | Weight = lean mass + fat mass | ±0.3 kg | Flag all three fields |
| I2 | Body fat % = fat mass ÷ weight × 100 | ±0.5 points | Flag body fat % and fat mass |
| I3 | Skeletal muscle mass < lean mass, and SMM ÷ weight between 0.25 and 0.60 | — | Flag SMM |
| I4 | **BMR ≈ 370 + 21.6 × lean mass** (InBody's own formula) | ±2% | Flag BMR or lean mass |
| I5 | Total body water ≈ 0.73 × lean mass | ±6% | Flag TBW |
| I6 | ECW/TBW between 0.30 and 0.45 | — | Flag. Values outside 0.36–0.40 are *shown* with neutral wording, never interpreted medically |
| I7 | Visceral fat level 1–30, InBody score 0–100 | — | Flag |
| I8 | Test date not in the future and not more than 2 years old | — | Flag the date |
| I9 | Weight within ±10% of the user's latest app weight (if one exists from the last 30 days) | — | A non-blocking "Is this your report?" prompt |
| I10 | Any field with `confidence: "low"` | — | Flag the field |

**What flags do:** flagged fields go into `fields_needing_review` (`02 §5.11`). The app
highlights them, shows the source image zoomed to the relevant area, and the user
confirms or corrects each one before `POST /inbody/{id}/confirm`.

**What's stored:** the raw extraction is kept in `raw_extraction` (`01 §8.2`), so the
evaluation can measure how often users corrected each field.

### 2.4 What a confirmed reading changes

In one transaction (`02 §5.11`):
- a `weight_entry` with `source = 'inbody'`;
- a job that recalculates the calorie target with **Katch-McArdle** (`06 §3.1`);
- Pro: the adaptive engine receives an extra calibration point.

**What the user sees:**
- **Free (1 reading a month):** a readout screen with plain-language explanations of each
  value, written as templates (`content/body/inbody_explainers_v1.yaml`), for example
  *"Skeletal muscle mass is the muscle you train. More of it raises the calories you burn
  at rest."* There's no medical interpretation.
- **Pro:** trend charts across readings, plus the coach's explanation in chat and in the
  weekly review (`05 §10`), using the numbers from tools.

### 2.5 Evaluation (`scripts/eval_inbody.py`)

**Test set:**
- 60 real sheets, from adults who consented through the owner's gym contacts, with
  identifiers redacted before storage;
- 20 hard cases: lb units, glare, skew, crumpled paper, a partial crop, a screen
  photographed at an angle.

**Ground truth** is typed in by hand twice, and the two entries are reconciled.

| Metric | Gate |
|---|---|
| Field-level exact match (to the printed precision), clear photos | **≥ 97%** |
| Field-level exact match, hard cases | ≥ 90% |
| Errors caught by the validator or flagged as low confidence | **≥ 95% of the wrong fields** |
| A non-InBody document recognised as such | 100% of 20 negative examples |

It runs on every prompt or model change. The report is written to
`training/reports/inbody/<date>.md`.

---

## 3. Weight and trend

- **Where weights come from:**
  - manual entry, which can be offline (`PUT /weights/{id}`, an ID from the phone);
  - confirmed InBody readings;
  - P2: HealthKit and Health Connect (§6).

  Imports are deduplicated by `external_id` (`01 §8.1`).
- **The trend** (B3) is computed by the nightly job into `body.trend_daily`, and for the
  live chart in the app from the same formula (shared test vectors, `14 §6`).
- **Display:** raw entries as dots, the trend as a line, and the weekly rate as text ("−0.4
  kg/week"). If an entry differs from the trend by more than 3%, the screen notes "Daily
  weight changes with water and food; the trend is what counts."
- **Guidance shown when adding a weight:** "Same time, ideally in the morning after the
  bathroom, before eating." It's shown once, and then available behind an info button.

---

## 4. Check-in photos (v1)

### 4.1 Flow

1. **Start:** from Progress → Check-ins, or from the 4-weekly reminder (`10`). The
   first time, the app shows the consent screen for `body_photos_store` (`01 §3.7`),
   which explains storage, face blurring, deletion, and that no one at the company views
   the photos.
2. **Set-up screen:**
   - fitted sportswear (with a clear "no nudity" message);
   - the phone on a stand or propped up at about hip height, 2–3 m away;
   - light from the front, a plain background;
   - the same place and time as last time.
3. **Three photos:** front, side, back (§4.2), each taken with the camera or picked from the
   library, and uploaded as soon as it's added (`PUT /checkins/{id}/photos/{view}`,
   `02 §5.12`).
4. **Done:** after `POST /checkins/{id}/complete`, the comparison screen (§4.7) opens,
   showing the latest check-in against the first (free) or against a check-in the user
   picks (Pro).

### 4.2 Adding and checking each photo

*Amended 2026-11-13 (owner). Was (2026-11-10): the app's own camera with a level indicator and a
self-timer, then an instant check on the phone with MediaPipe in `modules/body-capture`, with
blocking pose rules for every view. Tried on a real iPhone 12, correct side and back photos were
rejected again and again, and following the hint didn't help. In a true profile MediaPipe has to
guess where the far shoulder is, so "the shoulders overlap within 15% of torso height" fails on
a correct side photo; from behind it often still reports the nose as visible, so "Turn around"
fires on a correct back photo. Clear instructions and the user's own camera or library give the
same comparisons with far less friction, and the rules that remain can be judged reliably.*

**How a photo is added:**
1. **Instructions** for the view: a reference drawing, the checklist below, and the previous
   check-in's photo for that view as a small thumbnail ("match this one"). **Consistency between
   check-ins is the single biggest factor in useful comparisons**, so the screen says so.
2. **Take photo** (the system camera) or **Choose from library**, both through
   `expo-image-picker`. The picker hands over a JPEG; one image per view.
3. **Upload** at once (`PUT /checkins/{id}/photos/{view}`). The server's check (§4.3) answers:
   - **Rejected** (`422 PHOTO_REJECTED`): the photo, **every** failed check's hint as a list of
     adjustments (`details.checks`), and **Retake** or **Choose another**. Nothing is stored.
   - **Accepted:** a tick, then the next view.

   *Amended 2026-11-13, later the same day (owner): failed checks were advice the user could
   keep; now every one rejects. Phase-2 measurements (§5) need consistent photos, and a stored
   photo that's too far away, cut off, tilted or badly lit would add noise to every comparison.*

**The checklist** (all views unless noted):
- fitted sportswear, and no nudity;
- the phone upright at about hip height, 2–3 m away: on a shelf, propped up, or held by
  someone else;
- the whole body in the photo, head to feet;
- light from the front, a plain background, not in front of a window;
- front and back: arms slightly away from the sides, feet about hip-width apart;
- side: a full profile, arms relaxed;
- the same place, time of day and clothes as last time.

**The checks** (run by the server only, with tolerance `POSE_SERVER_TOLERANCE`; every one
rejects):

| Check | Rule | Outcome | Hint |
|---|---|---|---|
| One person | No pose detected | **reject** `no_person` | "We couldn't find a person in this photo" |
| One person | Two or more poses (detection allows 2) | **reject** `multiple_people` | "Make sure only you are in the photo" |
| Clothing | Moderation, §4.4 | **reject** `nudity` | "Please wear fitted sportswear" |
| Whole body | Shoulders, hips, knees and ankles (and the nose, except from the back; for the side, the nearer of each pair) at visibility ≥ 0.6, within a 3% margin of the frame | **reject** `pose_invalid` / `whole_body` | "Your whole body should be in the photo, head to feet" |
| Distance | Nose-to-ankle height is 60–85% of the frame height | **reject** `pose_invalid` / `step_closer`, `step_back` | "Stand a little closer" / "Stand a little further away" |
| Front and back pose | Shoulders level within ±5°; arms 15–35° away from the body; feet about hip-width apart | **reject** `pose_invalid` / `shoulders_level`, `arms_away`, `feet_hip_width` | "Stand straight" / "Arms slightly away from your sides" / "Feet about hip-width apart" |
| Light | Person area 80–200 out of 255; background no more than 40 brighter than the person | **reject** `too_dark` / `light`, `backlit` | "Face the light" / "Avoid standing in front of a window" |
| Phone upright | Pitch and roll within ±3°, **only when `capture_meta` carries them** (the system camera and the library don't) | **reject** `too_tilted` / `phone_upright` | "Keep the phone upright" |

- **No rule checks which way the person faces.** The slot names the view, and the user sees
  the photo before keeping it.
- **Every failed check is listed** in `details.checks`, in the table's order; `details.reason`
  and `details.check` are the first one's. The app shows them all, so one retake can fix
  everything.
- **What's stored with each photo** in `capture_meta` (`01 §8.3`): `source` (`camera` or
  `library`), the landmark coordinates (normalised) and brightness. That's used for alignment (§4.7) and diagnostics.
- **`modules/body-capture`** stays for the dev-only Capture lab and the Phase-2 measurement work
  (§5); the check-in flow doesn't need it, so check-ins also work in Expo Go.

### 4.3 Server processing (`app/body/checkins/service.py`, synchronous, ≤ 4 s p95)

1. **Checks before decoding:** consent `body_photos_store` is current, and the account is
   18+ and in good standing.
2. **Decode** with the pixel-count guard against decompression-bomb images (`02 §11`).
   JPEG only, 8 MB at most.
3. **Remove EXIF and normalise orientation:** apply the EXIF orientation, then re-encode
   without metadata (B8). Resize to a 2048 px long edge.
4. **The checks** of §4.2 with MediaPipe Pose Landmarker (Python, the "full" model), with
   thresholds 20% looser than the table (`POSE_SERVER_TOLERANCE` 1.2). Any failed check →
   `422 PHOTO_REJECTED` (`no_person`, `multiple_people`, `pose_invalid`, `too_dark`,
   `too_tilted`) with every failed check in `details.checks`.
5. **Moderation** (§4.4), in the inference service with the pose check. A failure →
   `422 PHOTO_REJECTED, reason: nudity`.
6. **Face blur** (§4.5).
7. **Thumbnail** at 512 px, from the blurred image.
8. **Store** both objects under `u/{user_id}/checkins/{checkin_id}/{view}-{uuid}.jpg`
   (`02 §11`), then insert the `body.photo` row. **If anything fails, nothing is
   stored.** If an object was written and the database insert failed, the weekly orphan
   sweep deletes it (`01 §10.2`).

### 4.4 Moderation (B6)

- **Where:** the inference service (`11 §4`), in the same internal call as the pose check
  and face detection (`POST /internal/v1/body/analyze`). The API sends the re-encoded,
  EXIF-free image at 2,048 px; nothing leaves our infrastructure, nothing is kept by the
  inference service.
- **Model:** `Marqo/nsfw-image-detection-384`, **Apache-2.0** (licence checked on its model
  card, 2026-11-09), a ViT-Tiny at 384 × 384 through `timm` (Apache-2.0). Used exactly as
  published: no training, no fine-tuning (D16's spirit: no model of ours to defend). It's
  registered in `ml.model_version` (task `body_moderation`) like every model, with its
  sha256, so a change of model is a promotion with an evaluation (§4.6), never a silent swap.
- **Reject** when the NSFW probability is at or above `MODERATION_NSFW_MIN` (default
  **0.80**, a provisional starting point until the §4.6 false-rejection gate sets it). The rule, the label it reads and the
  threshold are pinned in `content/body/moderation_v1.yaml` against the model version.
  **Swimwear and sports bras are expected and must pass.**
- **The score is stored** as `body.photo.nudity_score` (0–1) on every accepted photo, so a
  threshold change can be checked against what was accepted.
- **If the inference service can't answer, or the model isn't loaded:** `503`, "Please try
  again in a minute." **A photo is never stored without passing moderation.** Production
  refuses to start with the stub moderator (like an unreviewed safety file).
- **Logging:** the score, the threshold and the model version. Never the image.
- **Privacy:** no processor sees body photos, so `12 §4` lists none for them.
- **Cost:** CPU time on the inference service (to be measured in the §4.6 timing run); no per-image fee.
- **Known limits, recorded:** the training data is the maker's own and not published, so
  its coverage of skin tones and body types can't be checked; the §4.6 sportswear set is
  how we test that it doesn't reject legitimate photos unevenly.

### 4.5 Face blurring (B7)

1. **Front and side views:** MediaPipe Face Detector (the full-range model, for faces
   2–3 m away). Each detected face box is enlarged by 40% and given a strong Gaussian
   blur (σ = 0.15 × box width) plus pixelation, so it can't be reversed by sharpening.
2. **Backup for every view:** a head region built from the pose landmarks (nose, eyes,
   ears, mouth), enlarged by 60%, is **always** blurred as well. Even if face detection
   misses (a side profile, a small face), the head is blurred.
3. **Back view:** only the backup applies. It's harmless when the face isn't visible.
4. `face_redacted = true` is recorded. **No unblurred version is ever stored.**

### 4.6 Evaluating moderation and blurring

- **Sportswear test set:** 200 photos of consenting adults, using the app's own capture
  flow. It deliberately covers a range of skin tones, body sizes and builds, and
  clothing: a sports bra with shorts, swimwear, t-shirts, loose clothing. It also covers
  different lighting and backgrounds.

| Metric | Gate |
|---|---|
| Photos of legitimate sportswear wrongly rejected | **≤ 2%** (tune `MODERATION_NSFW_MIN`) |
| Heads blurred on front and side views (manual check) | **100%** |
| A blurred face isn't identifiable (2 reviewers) | 100% |
| End-to-end processing time | p95 ≤ 4 s |

- **How detection of explicit images is evidenced.** **We don't collect explicit test
  images**: a deliberate legal and ethical choice, recorded here. So detection rests on two
  things, stated honestly:
  1. **The model's published figures**, which we haven't verified: 98.56 % accuracy on its
     maker's 20,000-image test set (10,000 NSFW), per its model card.
  2. **What a miss costs here.** Check-in photos are visible **only to the person who took
     them**: never shared, never shown to staff, never sent to a language model (B9, PR-6),
     always face-blurred, and deletable at any time. Moderation's job is that **we don't
     store explicit images**, not protecting other viewers from them. A miss means an image
     only its owner can see sits in their private vault until they delete it.
  - Revisit (and add a second model or a vendor) if check-in photos are ever shown to anyone
    other than their owner.

### 4.7 The vault and comparing check-ins

- **Storage:** private, encrypted at rest, served through 5-minute signed URLs
  (`02 §5.12`). **No staff access path** (`12 §9`).
- **Alignment for comparing:**
  - from each photo's landmarks, scale so that nose-to-mid-ankle height is the same in
    both;
  - centre on the mid-hip point;
  - crop to the same aspect ratio.

  The server computes this and returns it as `alignment` (crop boxes) in
  `/checkins/compare`, and the app applies it.
- **Comparison views:**
  - side by side;
  - **an overlay slider** (drag to reveal one photo over the other; Pro);
  - a timeline grid (Pro).
- **Free:** first vs latest only (`00 §5`). **Pro:** any two, plus the timeline, plus
  "export my photos" (part of the data export, `02 §5.2`).
- **Wording on these screens:** neutral, about progress over time ("Week 0 → Week 8").
  No body-related labels, scores or judgements (B9).

### 4.8 Deleting photos and withdrawing consent

- **Deleting** a photo or a whole check-in removes the rows immediately and the files
  through the cleanup trigger (`01 §10.2`).
- **Withdrawing `body_photos_store`** deletes **every** check-in photo after an explicit
  confirmation (`02 §5.2`). The check-in rows remain, with dates only, so the history
  timeline still shows when check-ins happened (each goes back to `capturing`).
  - It runs as the `delete_consented_data` job (`app/identity/consent_cleanup.py`) and deletes
    what existed **when the user withdrew**: photos taken after opting in again survive.
  - An upload in flight when consent is withdrawn re-checks consent at the moment of storing,
    so it stores nothing.
  - The files go through `ops.object_gc`, emptied every 15 minutes (`scripts/run_object_gc.py`).

---

## 5. Phase 2: body measurements and body-fat ranges (not built until the gates pass)

### 5.1 Choosing between a vendor and our own pipeline

**Option A: a vendor SDK** (3DLOOK, Prism Labs, Bodygram, or similar). Each candidate is
judged on the same protocol (§5.4):
- accuracy against tape measurements;
- data processing terms: no keeping of images, a data processing agreement, the region;
- cost per scan and any monthly minimum;
- how it fits our capture flow.

**Option B: our own pipeline** (§5.2–5.3).

**Decision rule:** if a vendor passes the gates at less than $0.10 per scan, with
acceptable data terms, use the vendor. Otherwise build Option B.

### 5.2 Option B: measurements from the existing photos

1. **Silhouettes:** MediaPipe's multi-class image segmenter (person, clothing, skin)
   applied to the front and side photos.
2. **Scale:** pixels to centimetres from the user's known height. Height in pixels is
   from the top of the head (the top of the silhouette) to the heels (the heel and foot
   landmarks).
3. **Width and depth at standard levels:** the waist (the narrowest point between the
   lowest rib and the hip landmarks, front view), the hips (the widest point around the
   hip landmarks), mid-thigh, chest, and upper arm. The side view gives the
   front-to-back depth at the same heights.
4. **Circumference** at each level from Ramanujan's ellipse approximation, using width
   and depth: `C ≈ π[3(a + b) − √((3a + b)(a + 3b))]`.
5. **Calibration:** a linear correction per measurement site, fitted on the development
   set of tape-measured users (§5.4). The ellipse model overestimates some cross-sections
   and underestimates others in systematic ways.

### 5.3 Body-fat range

- **Relative fat mass (RFM):** `RFM = 64 − 20 × (height / waist) + 12 × sex`, with sex =
  1 for female and 0 for male. It's a validated formula against DXA that needs only
  height and waist, and the waist comes from §5.2.
- **Personal calibration:** when a user has **2 or more** InBody readings, each within 7
  days of a check-in, the offset is `median(InBody body fat − RFM_photo)`, shrunk toward
  0 with the factor `n / (n + 2)`. It's applied to future check-ins.
- **Shown as a range:** "about 24–28%". The width comes from the calibrated error (the 10th
  to 90th percentile on the development set), narrowed for calibrated users according to
  their observed spread. **A single decimal value is never shown** (B10).

### 5.4 Gates (all must pass on a held-out test set before release)

**Data:** at least **80 consenting adults**, measured by tape following a written
protocol: two measurements per site by a trained person. They're photographed with the
app's own capture flow, and 50 of them also have an InBody reading on the same day. Of
those 80, 50 are used for development and 30 for the test.

| Metric | Gate |
|---|---|
| Waist mean absolute error against tape | **≤ 3.0 cm** |
| Hip mean absolute error | **≤ 3.5 cm** |
| Repeatability (two check-ins 10 minutes apart, same person) | Waist difference ≤ 1.5 cm in 90% of pairs |
| Body-fat range contains the InBody value (InBody as reference, not truth) | **≥ 80%** |
| Calibrated users: range contains InBody | ≥ 85% |

**If the gates fail,** phase 2 stays switched off (`features.body_measurements = false`).
The photo-only feature continues unchanged.

### 5.5 Wording

- **Allowed:** "Estimated waist: 84–88 cm", "Estimated body fat: about 24–28%", "Change
  since week 0: waist −3 cm".
- **Never:** single-decimal body fat, "accurate", "medical-grade", any diagnosis (for
  example "obese"), or comparisons with other people (`12 §7`).

---

## 6. HealthKit and Health Connect (P2)

- **Libraries:** `react-native-health` (iOS HealthKit) and `react-native-health-connect`
  (Android), with their Expo config plugins.
- **Read only:** weight, body-fat percentage, lean body mass (from smart scales), steps,
  workouts (imported as `training.workout` with `source = 'healthkit'` or
  `'health_connect'`, without sets), and sleep duration (used only as coach context).
- **Not used for calorie targets:** active energy. The PAL in `06 §3.2` already includes
  activity, so using it would count it twice.
- **When it syncs:** when the app opens and after a workout ends. There's no background
  sync in P2. Deduplication uses `external_id` (`01 §8.1`).
- **Store rules:**
  - HealthKit data is never used for advertising or marketing (Apple 5.1.3), and never
    sent to ad SDKs;
  - permission screens explain each data type;
  - Android Health Connect's permission declarations and its privacy-policy link are set
    up in the Play Console.

---

## 7. Code layout

```
backend/app/body/
  inbody/extract.py · inbody/validate.py · inbody/schema.py · prompts/inbody_extract_v1.md
  trend.py                       # EWMA shared with engine/core/adaptive.py
  checkins/service.py · checkins/pose.py · checkins/moderation.py · checkins/redact.py · checkins/align.py
  measure/  (P2) segment.py · girths.py · rfm.py · calibrate.py
backend/content/body/inbody_explainers_v1.yaml · moderation_v1.yaml
mobile/modules/body-capture/   (Swift + Kotlin, MediaPipe Tasks Pose Landmarker lite, motion sensor;
                                the dev Capture lab and P2 only, not the check-in flow)
```

| Config key | Default |
|---|---|
| `INBODY_MODEL` | `claude-sonnet-5-5` |
| `MODERATION_NSFW_MIN` | 0.80 |
| `POSE_SERVER_TOLERANCE` | 1.2 |
| `CHECKIN_REMINDER_DAYS` | 28 |
| `features.body_measurements` | false |

---

## 8. Acceptance criteria

| FR | Accepted when |
|---|---|
| FR-B1 | The §2.5 gates pass. Nothing unconfirmed affects targets (an integration test). A low-confidence or failed-rule field is always flagged. |
| FR-B2 | The trend matches the shared test vectors on the phone and the server. Health-app imports deduplicate correctly. |
| FR-B3 | On 4 test phones, a check-in can be completed in under 3 minutes, with the camera and with library photos. The server answers within 4 s p95. A photo failing any §4.2 check is rejected, nothing is stored, and the response lists every failed check (an API test). A correct side and back photo are never refused for the direction the person faces (no such rule exists; a test pins it). |
| FR-B4 | The §4.6 gates pass. EXIF is removed (a test inspects the stored bytes). Nothing is stored after a rejection or a moderation outage. |
| FR-B5 | Free users see first vs latest only (an API test: any other pair returns `403`). Pro comparisons are aligned within 3% height difference. |
| FR-B6 | The §5.4 gates pass on the held-out set, otherwise the feature stays off |
| FR-B7 | Imports cover the listed types, there are no duplicates, and nothing reaches an ad SDK |

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why use a language model to read InBody sheets instead of OCR?"**
A: The layouts vary by model and region, phone photos are skewed and glary, and units
differ. Plain OCR gives text, not *which number is which*. The model gives labelled
fields, and our validator then checks them against InBody's own maths (lean + fat =
weight, BMR = 370 + 21.6 × lean mass). The user confirms every flagged field (B1).

**Q: "Why always blur faces? Some users would like their face in their photos."**
A: In v1 the photos never leave the app, so the face adds no value and adds risk: a leaked
photo with a face is far more harmful. It's a conservative default that can be revisited
once there's a reason, such as sharing (B7).

**Q: "Why not build your own nudity classifier?"**
A: Training and validating one would need explicit training images, which we deliberately
don't collect. A mature service with clear "explicit" vs "swimwear/underwear" categories,
tested on our own sportswear set for false rejections, is the safer and more defensible
choice (B6, §4.6).

**Q: "Your research said photo body-fat estimates can be off by a lot for one person. Why
build them at all?"**
A: As ranges, calibrated per user against their own InBody, and gated on measured accuracy
against tape measurements. The feature only ships if it's honest. Until then, users get
the part that has no accuracy risk: consistent photos to compare (B10, §5.4).

## COMMON MISTAKES

- **Using unconfirmed InBody values** in targets (§2.3, §2.4).
- **Extracting the name or ID from the sheet** "to check it's theirs" (B2). Use I9
  instead.
- **Storing a photo before moderation finishes,** or when moderation is unavailable
  (§4.4).
- **Blurring only the faces that were detected,** without the head backup from the
  landmarks (§4.5).
- **Keeping the original EXIF**, or the unblurred original "just in case" (B7, B8).
- **Comparing photos without aligning them**, which makes differences in distance look
  like body change (§4.7).
- **Showing body fat to one decimal place** (B10).
- **Using HealthKit active energy for calorie targets** (§6).

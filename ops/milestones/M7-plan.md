# M7 plan: body

**Specs:** `prd/07` (§2–§4, §7–§8, decisions B1–B10), `prd/02 §5.11–§5.12`, `prd/01 §8.1–§8.3,
§10.2`, `prd/02 §11` (image handling), `prd/12 §9–§10`. **Definition of done (`prd/15` M7):**
AI-8 (`07 §2.5`), the `07 §4.6` gates, E2E-7, PR-2, PR-6 and PR-7 (`prd/14`). Phase 2 (`07 §5`,
measurements and body-fat ranges) and HealthKit / Health Connect (`07 §6`) are **not** in M7.

## Starting point

- **The schema is there** (M1, `alembic/baseline/60_body.sql`): `body.weight_entry`,
  `trend_daily`, `inbody_result` (with `raw_extraction`, `validation_flags`, `confirmed_at`),
  `checkin`, `photo` (with `capture_meta`, `face_redacted`), and the object-cleanup triggers on
  `inbody_result` and `photo`. Q18 and Q19 are in `app/db/queries/body.py`.
- **Weights exist** (M5 S5): `PUT /v1/weights/{id}` and `GET /v1/weights`. The engine reads the
  latest *confirmed* InBody reading for Katch-McArdle (`engine/service.py`), and
  `engine/core/trend.py` has `daily_means` and `trend_series`.
- **What's already wired:** the `inbody_extract` quota (`inbody_extract_per_month`), the consent
  routes (`/v1/me/consents`), storage (`app/storage.py`: local and R2), the job runner, and the
  coach's `log_weight` / `get_trends` tools.
- **No body code exists.** `app/body/`, `/v1/inbody`, `/v1/checkins`, `content/body/` and
  `mobile/modules/body-capture` are all new. The Progress tab is a "Soon" placeholder.

## The dependencies that shape the plan

- **A native module means leaving Expo Go.** `body-capture` (Swift and Kotlin, MediaPipe Pose
  Landmarker) can't run in Expo Go. The owner tests in Expo Go today, so the capture screen needs
  a **development build** (`expo prebuild` and `expo run:ios`, or EAS). Everything else in the
  Progress tab keeps working in Expo Go, and so does a fallback capture without live guidance;
  the server repeats every check anyway (B5).
- **AWS Rekognition** (B6) needs an AWS account, keys and the Organizations AI-services opt-out
  (O6 and `11 §10`). Until then the moderation client is behind an interface with a stub. Like an
  unreviewed safety file, production refuses to start without the real one, so **no photo is ever
  stored unmoderated** outside local and test.
- **The InBody extraction needs the Anthropic key** (Sonnet 5.5, B1). It's stubbed in CI like M6.
  AI-8 also needs **60 real sheets plus 20 hard cases**, with consent and identifiers redacted,
  and ground truth typed twice: that's an owner task (the gym contacts).
- **The §4.6 gates need 200 consenting sportswear photos** and two human reviewers for "a
  blurred face isn't identifiable". M7 builds the evaluation script and runs it on what exists. No
  explicit images are ever collected (the spec's recorded choice).
- **MediaPipe in Python** (the server pose check and face detection) is Apache-2.0. It goes in
  the `inference` extra next to torch, so the API image stays small.

## Steps (each a PR, reviewed by the owner before the next)

| # | Step | Tests (`07 §8`, `14`) |
|---|---|---|
| **S1** | **The trend everywhere (FR-B2).** `app/body/trend.py` re-exporting the engine's EWMA (α = 0.10, B3) as the only definition; the nightly job filling `body.trend_daily`; `GET /v1/weights` returning `trend[]`; shared test vectors `tests/vectors/trend_v1.json` read by both pytest and Jest; `mobile/src/features/progress/trend.ts` | The vectors match on both sides to 0.01 kg; gaps, several weighings a day, time zones; the nightly job is idempotent; `external_id` dedup on a retried import |
| S2 | **InBody backend (FR-B1).** `app/body/inbody/{schema,extract,validate}.py`, `prompts/inbody_extract_v1.md`, `POST /v1/inbody` (multipart, 202 and a job), `GET`, `PATCH` (row_version), `POST /{id}/confirm` (weight entry, Katch-McArdle recalculation, `keep_source`), list, delete; the 30-day sheet sweep; `content/body/inbody_explainers_v1.yaml` | I1–I10 each pass and fail on hand-built extractions; lb to kg; `INBODY_UNREADABLE` refunds; **nothing unconfirmed reaches a target** (integration); `health_data` consent; EXIF gone from the stored sheet (PR-2); the extraction request shape on a stub |
| S3 | **InBody evaluation (AI-8).** `scripts/eval_inbody.py` (field-level exact match, clear vs hard, caught-error rate, the 20 negatives), the ground-truth format and the reconciliation of the two typed entries, a report to `training/reports/inbody/` | The scorer on synthetic ground truth; the gate maths; the script skips loudly with no key or no set. **The real run is a handoff** (key + sheets) |
| S4 | **Check-in server pipeline (FR-B4).** `app/body/checkins/{service,pose,moderation,redact,align}.py`: the consent and age checks, the decompression-bomb guard, EXIF strip and re-encode, the server pose check (tolerance 1.2), moderation behind an interface (stub + Rekognition client, `content/body/moderation_labels_v1.yaml`), face blur with the pose head region as the backup, the thumbnail, store then insert; the `/v1/checkins` routes from `02 §5.12` | PR-2 (the stored bytes have no EXIF, GPS or maker data); a rejection or a moderation outage stores nothing; `PHOTO_REJECTED` reasons; `CHECKIN_INCOMPLETE`; `face_redacted` always true; 5-minute signed URLs; production refuses the stub moderator; p95 ≤ 4 s on the test machine |
| S5 | **The vault, comparison and deletion (FR-B5, PR-6, PR-7).** Alignment from the landmarks, `GET /v1/checkins/compare` (free: first vs latest only, `403 PRO_REQUIRED` with `compare_any_checkins`), deletes through the cleanup trigger, withdrawing `body_photos_store` deleting every photo and keeping dated rows; the PR-6 guards (body-image payloads refused by the coach and recognition clients; a static check that `body/checkins` has no import path to `coach/llm`) | Every free pair except first-latest is a 403; aligned heights within 3 %; PR-6's refusal and import check; PR-7's withdrawal with the cleanup confirmed (objects gone); the orphan sweep |
| S6 | **The `body-capture` module (FR-B3, phone half).** `mobile/modules/body-capture` (Expo Modules API; Swift and Kotlin; MediaPipe Pose Landmarker lite in image mode; the motion sensor), the §4.2 check table as **pure TypeScript** fed by the module's landmarks, so it's testable in Jest; the self-timer and shutter; the **instant check of the taken photo** (tilt reported first on the phone); the ghost overlay; an image-injection hook for preview builds (E2E-7). *Amended 2026-11-10 (owner): live guidance with auto-capture replaced by the instant photo check, `prd/07` B5 and §4.2.* | Every §4.2 rule on recorded landmark frames (pass and each hint); the instant check agrees with the server on the shared vectors and answers within 1 s on the iPhone 12; the module builds for iOS in a development build. Android builds in CI only, until there's a phone |
| S7 | **The Progress tab.** The weight chart (dots, the trend line, the weekly rate, the 3 % note), the add-weight guidance; InBody upload → review the flagged fields over the zoomed sheet → confirm, the free readout with the explainers, Pro trends; check-ins: consent screen → set-up → three guided captures → comparison (side by side; Pro overlay slider and timeline); delete and withdraw; neutral wording (B9) | Jest: the chart from vectors, the InBody review and confirm, a check-in end to end with the injected images, free vs Pro comparison, consent withdrawal, 44 pt and 200 %; the E2E-7 Maestro flow written |
| S8 | **Moderation and blur evaluation (`07 §4.6`).** `scripts/eval_checkins.py`: the sportswear false-rejection rate (to tune `MODERATION_EXPLICIT_MIN`), head-blur coverage, p95 processing time, a reviewer sheet for "not identifiable" | The scorer on a synthetic set; the timing harness. **The real gates are a handoff** (200 photos, AWS, 2 reviewers) |
| S9 | **Close-out.** E2E-7 on the phone available (development build), `M7-GATES.md`, `M7-report.md` | The definition of done above |

## Decisions (the owner answered on 2026-11-07)

1. **Order: weights and InBody first** (S1–S3), then check-ins (S4–S8).
2. **Test sets: the owner arranges them** through the gym contacts: the 60 + 20 InBody sheets
   and sportswear photos, with consent forms. M7 builds both evaluations and runs them when the
   sets arrive.
3. **No AWS for now; the owner says this was agreed for until the product expands.** **Decided
   2026-11-09 (S4):** B6 now uses `Marqo/nsfw-image-detection-384` (Apache-2.0) in our own
   inference service; detection is evidenced by its model card (unverified) plus the low cost
   of a miss (photos are private to their owner). `07` B6/§4.4/§4.6, `11` I5, `12 §4` and `13`
   amended. **Still open:** `11` I4's off-site backups in AWS S3 (an M8/infra call).
4. **The guided camera and Expo Go: open, decided at S6.** Logging in doesn't change this: Expo
   Go can't load a custom native module whoever is signed in. The login only makes EAS Build
   possible. The choices:
   - (a) a development build (local `expo run:ios` with Xcode, or EAS) for the full live guidance;
   - (b) an Expo-Go-only capture: `expo-camera` plus `expo-sensors` for the level, a manual or
     timer shutter, and the server's pose check answering with the same plain-language hints.
     This means no live pose and no auto-capture, so FR-B3's "photos outside the thresholds
     don't auto-capture" becomes "are rejected with a hint", which is a spec change.

## Handoffs (need the owner; never faked)

- **The Anthropic key** for the real InBody extraction and AI-8.
- **60 + 20 InBody sheets** with consent, redacted, typed twice.
- **AWS** (Rekognition and the AI-services opt-out) and **200 sportswear photos** with two
  reviewers, for the §4.6 gates.
- **4 test phones** for FR-B3's "under 3 minutes" (one iPhone today).
- **Staging (O6)** for p95 under real storage.
- **The 4-weekly check-in reminder** is prd/10's sender.

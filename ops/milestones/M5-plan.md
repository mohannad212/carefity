# M5 plan: plan engine and training

**Specs:** `prd/06` (all, decisions E1–E11), `prd/02 §5.3, §5.10`, `prd/08 §4.3`, `prd/01 §4, §7`;
fixes **F15**. **Definition of done (`prd/15` M5):** `06 §14–§15` (FR-N9, FR-T1–T5, F15) and E2E-6.

## Starting point

- **The schema is already there** (M1): `training.exercise`, `program_template`, `plan`,
  `plan_session`, `plan_exercise`, `workout`, `workout_set`, `exercise_progress`,
  `nutrition.target`, `coach.profile` and `coach.injury`, with their RLS and named queries
  (Q12–Q17). M5 should need few or no migrations.
- **No engine code and no content exist.** `backend/app/engine/`, `backend/content/` and the
  `/v1` profile, plan, exercise and workout routes are all new. GP2's
  `services/recommendation_service.py` (one static formula, F15) is still served by the old
  `/api` routes; S5 retires it once `/v1` targets exist.
- **The app** has a Train tab placeholder and the outbox (M4 S3), which workouts reuse.

## The content dependency (O8)

The ~150 catalogue exercises and the 12 templates are **the certified coach's work** (O8, E3), and
none has been delivered. M5 doesn't wait for them, and doesn't invent them either:

- S2 builds the **formats, schemas, CI checks and the publishing scripts**, plus a small
  **development set**: about 40 exercises and drafts of the 5 free templates (1–4, 12), written
  from the spec's patterns. Each is marked `source: carefity-dev`, and every draft template has
  `reviewed_by: null`.
- **`publish_templates.py` refuses a template without `reviewed_by`** (E3). Local and staging
  runs can pass `--dev-unreviewed`, which publishes it marked `dev_unreviewed` in `body`. The
  flag is refused when `APP_ENV=production`.
- When O8 delivers, the coach's files replace the development set through the same pipeline.
  FR-T1 (150 exercises, each with contraindications and a licence) stays open until then.

## Steps (each a PR, reviewed by the owner before the next)

| # | Step | Tests (`06 §14`) |
|---|---|---|
| **S1** | **Energy and macros (pure core).** `app/engine/core/types.py` (`EngineInput`, `Injury`, `TrainingHistory`, `IntakeHistory`), `energy.py` (Mifflin-St Jeor / Katch-McArdle per E7, PAL with the consistency rule, goal adjustments, the deadline check and `realistic_target_date`), `macros.py` (protein on the BMI-27 reference weight, fat, carbohydrates with the 50 g floor order, fibre, rounding), the §3.5 floors, and `compute_targets()` returning the target plus its `inputs` and explanation (F15). `ENGINE_VERSION`. No database, clock or network (E2) | Golden: 12 hand-worked people (male, female, sex not stated; BMI 18–40; with and without lean mass). Hypothesis: kcal ≥ floor, deficit ≤ 25%, rate ≤ 1%/week, `4p+4c+9f` within ±2% (V2), no deficit under `no_weight_loss_targets` / `pregnancy_mode` / BMI < 18.5, determinism. A test that `engine/core` imports nothing from `app.db` and never calls `date.today()` |
| S2 | **Catalogue and templates as content.** `content/exercises/*.yaml` + `fallbacks.yaml`, `content/templates/*.yaml` + `schema.json` (§4.1), `scripts/seed_exercises.py` (idempotent upsert by slug), `scripts/publish_templates.py` (new `(slug, version)` rows, the `reviewed_by` rule above), the development set, `GET /v1/exercises` (ETag) | Schema validation of every file; seeding twice changes nothing; an unreviewed template is refused (and refused with `--dev-unreviewed` in production); slugs referenced by templates exist |
| S3 | **Selection, starter plan, validator.** `core/selection.py` (candidates, mild injuries ranked last, the 4-key ranking with the `(user_id, slot_key)` hash, fallbacks), `core/plan_builder.py` (template choice, weekdays, `starts_on`, sets/reps/RIR, loads only from history), `core/validator.py` (V1–V18, `{ok, violations}`), `core/deload.py` | Template simulation: every template × 20 equipment/injury profiles (slots fillable, V7, V9). Hypothesis: V3/V4 never violated, the same input gives the same plan. FR-T2: the starter plan in < 200 ms |
| S4 | **Progression.** `core/progression.py`: double progression and the increment table, bodyweight → `progression_next`, the 2-session reduction, Epley e1RM with RIR (≤ 12), related-exercise seeding at 80%, the "last time → today" text | FR-T3/T4: 10 scripted sessions give the §9 loads |
| S5 | **Profile, targets and plans API.** `GET/PUT /v1/me/profile` (with `plan_update_suggested`), `PUT/DELETE /v1/me/injuries/{id}` (with `affected_exercises[]`), `PUT /v1/weights/{id}` and `GET /v1/weights` (brought forward from M7: the engine needs a weight), `app/engine/service.py` (loads `EngineInput`, one transaction), `POST /v1/plans/generate` (starter; `plan_regen` quota), `GET /v1/plans/active` (ETag), `GET /v1/plans/{id}`, `POST /v1/plans/{id}/activate` (§12, writes `nutrition.target` with `plan_id`), the draft-expiry job, `openapi/v1.json` | Lifecycle (one active plan; undo within 7 days; `409 PLAN_NOT_ACTIVATABLE`); target `inputs` name the formula (F15); Katch-McArdle only with a confirmed InBody ≤ 90 days; DB-12 Q12–Q14 |
| S6 | **Workouts API.** `PUT/GET/DELETE /v1/workouts/{id}`, `GET /v1/workouts`, `GET /v1/exercises/{id}/history`, `GET /v1/exercise-progress`; completing a workout updates `exercise_progress` in the same transaction, locking in `exercise_id` order; `progress_updates` for PRs; workouts in `/v1/sync/changes` | `row_version` conflicts; replacing sets; PR detection; concurrent completions don't deadlock; DB-12 Q15–Q17 |
| S7 | **The app: Train tab and workout session.** A profile form under Settings (the onboarding chat is M6), the plan view, the session screen (suggested loads, set logging with steppers, the rest timer with sound, haptic and a local notification), workouts through the outbox, PR celebration, targets on Today | Jest: offline session end to end, timer behaviour, outbox collapse of set edits; E2E-6 Maestro flow written |
| S8 | **Weekly metrics, adaptive targets, block ends.** `core/weekly.py` (§8 metrics for everyone; the adjustment table for Pro), `core/adaptive.py` (§3.6), the Sunday-night job, the free template review, block end (repeat with progression; A/B rotation every second block), undo within 7 days | Adaptive: synthetic users converge within ±7% of effective TDEE in 21 days and never move > 150 kcal/week; FR-T5: a 6-week simulated user gets exactly the table's changes, each undoable; changes < 50 kcal skipped |
| S9 | **Pro personalisation and swap.** `app/engine/personalise.py` (option space, the Opus 5.5 structured call, one retry with violations, deterministic fallback, metered in `ops.ai_usage_event`), `POST /v1/plans/active/swap-exercise` (`403 PRO_REQUIRED` for free) | A stubbed model returning valid, out-of-space and malformed output (§14.5); V16; recorded responses replayed. Real calls need an Anthropic key on staging |
| S10 | **Close-out.** E2E-6 on the phones available, `M5-GATES.md`, `M5-report.md` | The definition of done above |

## Decisions for the owner

1. **The development content** (above): OK to build on a `source: carefity-dev` set until O8
   delivers, with publishing gated by `reviewed_by` everywhere except `--dev-unreviewed` off
   production?
2. **Weights move from M7 to M5 S5** (the engine can't run without a weight). The weight trend and
   InBody stay in M7.
3. **A plain profile form in M5 S7** stands in for the onboarding chat (M6), so the plan can be
   tried on a phone now. M6 replaces the entry point and keeps the form under Settings.
4. **S9 (personalisation)** can move to M6 if you'd rather build it with the coach; then FR-T2's
   90-second personalised-plan half closes in M6.

## Handoffs (need the owner; never faked)

- **O8:** the coach's ~150 exercises and 12 templates, each with `reviewed_by` (FR-T1).
- **Exercise media** (illustrations or loops, licensed), referenced by `media_key`.
- **An Anthropic key on staging** for S9's real calls.
- **Phones** for E2E-6.

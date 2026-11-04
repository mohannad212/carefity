# M5 report: plan engine and training

**Dates:** 2026-11-04. **Plan:** `M5-plan.md`. **Gate ledger:** `M5-GATES.md`.
**Pull requests:** #31 kick-off + S1 · #32 S2 · #33 S3 · #34 S4 · #35 S5 · #36 S6 + S7 · #37 S8 ·
#38 S9 · S10 on `claude/vibrant-cannon-dag62r`.

## Result

M5 is **built and tested**; what needs the coach, staging or phones is handed off below. On
2026-11-04 every gate CHECK that can run here passed (evidence in `M5-GATES.md`): on the backend
ruff, black, mypy, the OpenAPI check and **345 tests without a database** (the Postgres suites
need Postgres 17's `MAINTAIN` grant, which this environment lacks, so CI runs them); on the mobile side **261 Jest tests in 25 suites**, tsc and eslint
clean, the generated API types current. CI was green on all eight M5 pull requests.

The milestone's "done when" (prd/15 M5: `06 §14–§15` and E2E-6) is **not yet fully met**:

- **FR-T1** needs the coach's 150 exercises and 12 reviewed templates (O8). M5 runs on a
  development set: 49 exercises and the 5 free templates, all `source: carefity-dev`, every
  template `reviewed_by: null` and published only with `--dev-unreviewed` outside production.
- **E2E-6** must pass on a phone against staging. Its logic is proven in Jest (G7) and the
  Maestro flow is written.
- **FR-T2's 90 s** for a personalised plan and the **recorded real responses** (§14.5) need an
  Anthropic key on staging. With stubs, every path (valid, out-of-space then retry, malformed,
  error, refusal, timeout) is tested, and the job's own timeout is 120 s within the app's 150 s.

## The plan, step by step

| Step | Built | Proven by |
|---|---|---|
| S1 Energy and macros | `engine/core` energy, macros, targets: Mifflin-St Jeor / Katch-McArdle (E7), PAL with the consistency rule, goal adjustments, the §3.5 floors, stored `inputs` (F15). Pure (E2) | G1 |
| S2 Content | YAML catalogue and templates with schemas and cross-checks, `seed_exercises.py`, `publish_templates.py` (E3), the development set, `GET /v1/exercises` | G2 |
| S3 Starter plan | Selection, the plan builder, the validator (V1–V18), deloads | G3 |
| S4 Progression | Double progression, the increment table, the reduction, bodyweight steps, Epley with RIR, related-exercise seeding | G3 |
| S5 Plan API | Profile, injuries, weights, `engine/service.py`, generate / active / activate with undo, targets on activation, the draft-expiry cron | G4 |
| S6 Workouts API | Workouts with `row_version`, `exercise_progress` recomputed under advisory locks, PRs, history, sync | G4 |
| S7 The app | Train tab, the profile form, the session screen offline, the rest timer, PR celebration, targets on Today | G7 |
| S8 Weekly | §8 metrics for everyone, Pro's table and the adaptive estimate (§3.6), the Sunday job, block ends with A/B rotation, undo | G5 |
| S9 Personalisation | The option space, the Opus 5.5 call with one retry and a deterministic fallback, metering, the swap (`403 PRO_REQUIRED`) | G6 |
| S10 Close-out | GP2's `/api` retired (below), `M5-GATES.md`, this report | G8–G11 |

## prd/06 §15 acceptance

| FR | Status |
|---|---|
| FR-N9 | **Met.** Golden examples (12 people), Katch-McArdle only with a confirmed InBody ≤ 90 days (API test), adaptive estimates Pro only with the property tests |
| FR-T1 | **Open** (O8): 49 of 150 exercises, development content |
| FR-T2 | Starter plan < 200 ms: **met**. Personalised within 90 s with the validator report in `snapshot`: the report is there; the timing needs the staging key |
| FR-T3/T4 | **Met.** The 10 scripted sessions give §9's loads |
| FR-T5 | **Met.** A 6-week simulated user gets exactly the table's changes, each undoable |
| F15 | **Met.** The target's `inputs` name the formula and its inputs |

## S10: GP2's `/api` retired

`/v1` replaced each of GP2's remaining routes (auth, users, meta, recommendations), and their
tables (`user`, `meal_log`, `food_item`, `meal_item`, `recommendation`) were never in the
Carefity migrations, so those routes couldn't answer against a migrated database. Removed:

- `app/api/{auth,users,meta,recommendations}.py`, `app/services/`, `app/schemas/`, `app/ml/`
  (GP2's static recommendation formula, F15), `app/deps.py`, `app/security.py`,
  `app/db/{models,base}.py`, `app/core/{constants,enums}.py`;
- `scripts/seed_demo_user.py`, `scripts/seed_food101_classes.py`;
- their tests (`tests/conftest.py`, `test_m1_models.py`, `test_m2_auth.py`, `test_m6_users.py`,
  `test_m7_*.py`), which ran on SQLite against the GP2 models;
- GP2's error envelope: `app/core/errors.py` keeps only the inference service's exceptions,
  and `install_problem_handlers` no longer takes GP2 fallbacks, so **every path, `/v1` or
  not, gets the prd/02 §3 problem shape** (an unknown path is a `NOT_FOUND` envelope);
- the GP2-only settings (`jwt_algorithm`, `access_token_expire_minutes`, `max_failed_logins`,
  the three recommendation settings) and their `.env.example` lines; `SECRET_KEY` stays, as
  the sync-cursor key;
- `python-jose`, `passlib` and the `bcrypt==4.0.1` pin from `pyproject.toml` (F21, F22 now
  fully closed).

The served app has `/health`, `/ready` and `/v1` only. `openapi/v1.json` is unchanged (it was
always exported from `/v1` alone), so the app's generated types don't change either.

## Handoffs (need the owner; never faked)

| Item | Needs | Unblocks |
|---|---|---|
| The coach's content | O8 | FR-T1: 150 exercises with contraindications and licences; 12 templates with `reviewed_by`; production publishing |
| Exercise media | Licensed illustrations or loops | `media_key` on each exercise |
| An Anthropic key on staging | Owner | FR-T2's 90 s; recorded responses replayed as fixtures (§14.5); `FEATURE_PLAN_PERSONALISATION` on staging |
| Staging, an EAS Android build, phones | O6, Expo account, O10 | E2E-6 (G12) |
| The app's swap screen | M6 | The API exists; the screen arrives with the coach's plan proposals |
| Pro's AI-written weekly review | M6 (Batch API) | Until then every review is the template kind |

## Measured or checked here

- **Starter plan:** under 200 ms (FR-T2, `tests/engine/test_plans.py`).
- **Adaptive estimate:** ≥ 93 % of 1,200 synthetic users within ±7 % of the effective TDEE
  after 21 days, median error ~2 %; never more than 150 kcal a week (prd/06 Resolved questions).
- **Concurrency:** two simultaneous completions with the same exercises lost an update without
  the advisory locks (3 of 3 runs) and never with them.
- **Not measured** (needs phones and staging): the session screen on hardware, the rest-timer
  notification with the phone locked, the personalised plan's latency.

## Decisions made during M5

Recorded in prd/06 Resolved questions (S1–S9) and the four owner decisions in `M5-plan.md`.
S10 adds one: with GP2's `/api` gone, non-`/v1` errors use the `/v1` problem shape too.

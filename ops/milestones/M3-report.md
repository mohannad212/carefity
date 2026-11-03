# M3 report: recognition and nutrition core

**Dates:** 2026-11-03. **Plan:** `M3-plan.md`. **Gate ledger:** `M3-GATES.md` (unlazy format).
**Pull requests (stacked):** #17 S1 · #18 S2 · #19 S3 · #20 S4 · #21 S5 · #22 S6 · #23 S7.

## Result

M3 is **built and tested locally**; five items need the owner's resources and are handed off
below. The checks behind gates G1–G11 were run as commands on 2026-11-03: **1,017 tests pass
(volume tests included), 2 skipped before the fix in the close-out commit, now 0**; ruff, black,
mypy, squawk and the OpenAPI check are clean. CI is green on #17–#21 and #23; #22 failed once
because `anthropic` wasn't declared in `pyproject.toml`; fixed and re-pushed.

## What M3 delivers, by decision

| | What was built | Proven by |
|---|---|---|
| R1 | EfficientNet-B4 stays, served from the registry | G6, G7 |
| R2–R4 | Claude returns search terms only; its answer always needs confirmation; its certainty is a word | G9 |
| R5 | `claude-haiku-5-5`, effort low, 6 s, no retry, cached static prompt | G9 (request shape); AI-5 handed off |
| R6 | `llm/<slug>` labels cached with their food, through an owner function | G9 |
| R7 | USDA imported in full; no nutrition call at request time | G1 |
| R8 | Several foods per plate from the segmenter's mask | G6 |
| R9 | Temperature scaling and ECE, applied at serving | G8; the real fit is handed off |
| R10 | No model without a dataset manifest; `food101-2026-09.json` records Food-101's licence | G6 |
| R11 | Shadow runs on 20%; promotion and rollback are one transaction; 60 s hot reload | G6 |
| R12 | Photos kept only with `images_train` consent, without EXIF, as training candidates | G9 |
| F10 | The fallback replaces "carrot cake at 0.777" with a confirmed, named food | G9 |
| F11 | Food regions and whole-plate mode | G6, G9 |
| F12 | FNDDS imported; composite dishes resolve to it | G1 |
| F16 | Open Food Facts import and barcodes | G2 |
| F18 | Models in a separate service; the API imports neither torch nor OpenCV | G6 |

## Measured

- **USDA release:** 13,601 foods imported (Foundation 377, SR Legacy 7,793, FNDDS 5,431); 101/101
  labels resolve. 32 defaults are pinned after a by-hand review of all 101
  (`training/reports/label_map/2026-11-03.txt`); 13 labels get a cooking-method picker.
- **Search on the real import:** p95 18 ms over 10 everyday queries.
- **Barcodes:** imported products p95 < 300 ms; 100 unknown barcodes in a minute make ≤ 10 live
  calls (FR-N6).
- **Recognition through the API, real weights, the 6 weighed photos × 3:** p50 1.21 s, p95
  1.88 s (budget 3 s). 5/6 labelled correctly at ≥ 0.69; the soup photo (lobster bisque) came
  back as panna cotta at 0.36 and was correctly sent to confirmation and the fallback.
- **Portions on those photos (point estimate vs scale):** wings 326 vs 275 g, spaghetti 382 vs
  316 g, donuts 218 vs 203 g, fries 204 and 145 vs 169 g. These are M3b's subject.
- **Person check:** found a foot at the edge of the fries photo, so that photo would never go to
  the fallback.

## Negative controls (each made its test fail, then was reverted)

The FNDDS nutrient-number bug; the live-lookup budget raised to 1000; the day lock removed
(DB-7: the first version of this test passed without it, because the day-row insert and a shared
recent-foods row serialised the writers, so the test was rebuilt); the sync overlap set to 0
(DB-15); the artifact sha256 check removed; the quota refund removed; the person check removed;
the consent check removed (PR-1).

## Decisions recorded in the specs

prd/01: kcal limit 910, `ops.job.result`, `top_k` as an object, `ai_food_fallback`.
prd/02: the meal and sync gaps (UTC times, keyset paging inside a pull, job errors hidden).
prd/03: how the label map is seeded, USDA rounding, Open Food Facts flags and archiving, search
tie-breaks, the inference service as built, `POST /recognitions` as built. prd/15: GP2's
`/api/v1` recognition, nutrition and meal routes retired.

## Handoffs (never faked; each is an ABANDON in the ledger)

| Gate | Needs | Then |
|---|---|---|
| G14 AI-5 | O11's 300 labelled photos + an Anthropic key | `scripts/eval_fallback.py`; moves to M6 under S5 |
| G15 staging | O6: Render, R2, Sentry, deploy secrets | `render.yaml`, `deploy.yml`, `smoke_staging.py` are ready |
| G16 R9 fit | A Colab run on the Food-101 validation split | `training/calibrate.py`, then re-register with `--calibrated` |
| G17 photo sets | The owner's photos: 50 mixed plates, 20 FR-N1 photos, 300 for the card check | FR-N3, FR-N1, portion M1 |
| G18 full OFF | The first ~8 GB run | the staging cron |

## Follow-ups

- **The GP2 mobile app** lost its recognise, nutrition and meal routes; M4 rebuilds it on `/v1`.
- **Search ranking** is decent but literal ("rice" starts with "Rice, black, raw"). The recent
  foods bonus personalises it; synonyms and a popularity signal are P2 (prd/03 §8).
- **Prompt caching:** check `cache_read_input_tokens` on the first live fallback calls; the
  ~900-token prompt may be under Haiku 5.5's minimum cacheable prefix.
- **The gate-rejection share** (prd/03 §11) isn't measured: rejected photos write no event.
- **The checker:** G1–G12 are runnable; they become `[x]` once you approve them with
  `gate-check.mjs --approve` (each CHECK runs a test command in `backend/`).

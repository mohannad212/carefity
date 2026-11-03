# M3 plan: recognition and nutrition core

**Specs:** `prd/03` (all, decisions R1–R12), `prd/04 §5` M1–M2, `prd/02 §5.5–§5.7, §5.14`,
`prd/11 §4–§6`; fixes **F10, F11, F12, F16, F18**.
**Definition of done (`prd/15` M3):** DB-7, DB-15, DB-12 (Q1–Q5, Q20–Q23, Q30–Q32), PR-1; the
`03 §13` rows FR-N1, N2, N6, N7, N8, X3 and F12. AI-5 needs O11's 300 photos: without them the
fallback ships behind its switch and AI-5 moves to M6 (S5).

## How M3 changes the backend

- **The API process loses PyTorch** (F18). GP2's models (`app/ml/`) move into a separate
  service, `backend/inference/`, installed with the `inference` extra. The API calls it over
  HTTP (`POST /internal/v1/analyze`, `X-Internal-Auth`).
- **GP2's `/api/v1` recognition, nutrition and meal routes are retired.** The `/v1` routes in this
  milestone replace them, and they called USDA at request time, which R7 forbids. The GP2 mobile
  app loses those screens until M4 rebuilds it on `/v1` (decision recorded in `prd/15`).
- **Nutrition comes only from our own database** (R7): USDA is imported in full, Open Food Facts
  weekly. `usda_query_map.py` survives only as seed input for `label_food_map`.

## Steps

| # | Step | Decisions / fixes | Tests |
|---|---|---|---|
| S1 | **USDA import.** `app/nutrition/importers/usda.py` + `scripts/import_usda.py`: Foundation, SR Legacy and FNDDS CSVs, the nutrient map and energy priority, skip-and-count, one transaction per dataset, idempotent upserts. The `label_food_map` seed from `usda_query_map.py` (required terms, preparation-first ranking), and `scripts/label_map_check.py` (every active label × offered method resolves; a failing label fails the import). | R7, F12 | Fixture CSVs in FDC format; idempotent re-run; missing macros skipped; energy fallbacks; FNDDS composite dishes resolve; the real import + 101/101 check on the downloaded release |
| S2 | **Open Food Facts.** `app/nutrition/importers/off.py`: streamed JSONL(.gz), GTIN-14, the macro and kcal checks, `COPY` into a TEMP table, 10k-row merges, barcodes, archive after 3 missed imports, `ANALYZE`. `GET /v1/foods/barcode/{gtin}`: our database, then one live lookup inside the global 10/min budget (`off_live:global`), then `404` + a retry job. | F16, R7 | Fixture JSONL; the checks and counts; archiving; FR-N6 (p95 < 300 ms on imported products; 100 unknown barcodes/min never exceed 10 live calls/min, mocked OFF) |
| S3 | **Foods.** `GET /v1/foods/search` (the §8 ranking: recent, lab, FNDDS penalty, brands only on a brand token or the filter), `/foods/recent`, `/foods/{id}`, `POST/PATCH/DELETE /v1/foods` (custom foods and recipes, archived never deleted), `POST /v1/nutrition/preview`, `GET /v1/meta/food-labels` (ETag) | FR-N7, FR-N8 | Ranking; branded hidden; recipe per-100 g = weighted sum ±0.1; DB-12 Q20–Q23 |
| S4 | **Meals, days, sync, jobs.** `PUT/GET/DELETE /v1/meals/{id}`, `GET /v1/meals`, `GET /v1/days/{date}`, `GET /v1/days`, `GET /v1/sync/changes` (HMAC cursor, 30-day full resync), `GET /v1/jobs/{id}`. Server-side snapshots, `user_food_recent`, recognition confirmations (`chosen_label`, `confirmed_g`) | D18 | DB-7 and DB-15 through the API; version conflicts; 1–50 items; tampered cursor; DB-12 Q1–Q5, Q30 |
| S5 | **The inference service.** `backend/inference/`: gate, segmenter, food regions (§3.3), batched classification with temperature, portion (moved from `app/ml`), a person check; the registry (Q31, sha256, `torch.jit.load`, warm-up, 60 s hot reload with an atomic swap, shadow runs on 20%); `/ready`; 3 concurrent / queue 10 → 503. `scripts/register_model.py` (TorchScript export, manifest, metrics), promote / roll back in one transaction. Portion M1–M2 (the card path wired, dead references removed). | F18, F11, R1, R8, R9, R10, R11, FR-X3 | Regions on synthetic masks; registry sha256 mismatch refused; hot reload within 60 s (two instances, local); promotion/rollback one transaction; FR-N1 on the fixed photos; the API image imports no torch |
| S6 | **`POST /v1/recognitions`.** Input checks (`app/recognition/quality.py`), depth handling, the decision rules (§3.5), quota use and refund outside the transaction (`01 §15.3`), the Claude fallback (`anthropic` `messages.parse`, Haiku 5.5 low effort, 6 s, no retry, cached static prompt, annotated image, refusal), resolution (§4, §5.4: `llm/<slug>` labels), `ml.recognition_event` rows, `ops.ai_usage_event`, images kept only with `images_train` (R12) as `training_sample` candidates | F10, R2–R6, R12 | FR-N2 (the decision table; every §5.5 failure mode's quota effect), PR-1, a fake inference service and a fake Anthropic client; `scripts/eval_fallback.py` ready for AI-5 |
| S7 | **Staging and operations.** `render.yaml` (api, inference, worker, crons, Postgres), `.github/workflows/deploy.yml`, `scripts/smoke_staging.py`, backend Sentry (`sentry-sdk`, off without a DSN), the cron jobs (`off_import`, `usda_release_check`, `recognition_weekly_report`) as `cron:<name>` job rows, the model-rollback runbook | `11 §4–§6` | Cron jobs write their `ops.job` row; Sentry scrubs bodies; `render.yaml` validates. Deploying needs O6 |
| — | **Close-out** | | `M3-GATES.md` through unlazy's `gate-check.mjs`, then `M3-report.md` |

## Handoffs (need the owner; never faked)

- **O6 (Render, Sentry, R2):** staging deploys, the staging smoke test and FR-X3's staging run.
  The code and `render.yaml` ship; FR-X3 is proven locally with two inference instances.
- **An Anthropic API key:** the fallback is tested against a fake client. Live calls and AI-5 wait
  for the key and O11's 300 photos (AI-5 → M6 under S5).
- **R9 calibration of the current model:** needs the Food-101 validation split (about 5 GB, a
  Colab run). `training/calibrate.py` ships and is tested; the model is registered with
  `temperature = 1.0` and `calibrated: false` until then.
- **FR-N3 (50 mixed plates), FR-N1's full 20 photos, portion M1's 300-photo card set:** need the
  owner's photos. M3 runs on the photos in `backend/data/weighed/`.
- **The full Open Food Facts export (~8 GB):** the owner approved USDA downloads only; the OFF
  importer is proven on fixtures and its first full run is the staging cron.

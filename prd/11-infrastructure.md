# 11 — Infrastructure, Deployment, Operations & Disaster Recovery

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D12, D13, §8, §12), `01 §17`, `03 §12`, `04 §9`.

---

## WHY THIS FILE EXISTS

"Fast, strong, with the least amount of dropping" is a promise about operations as much as
code. This file specifies where everything runs, how it's deployed without downtime, which
jobs run on which schedule, how failures are detected, how each kind of disaster is
recovered from, and what it costs. It's written for a single person: everything is managed
or scripted, and every runbook fits on one screen.

## WHAT PROBLEM IT SOLVES

- **GP2 ran on one VM** with the models inside the web process (F18).
- **A paid product needs more:**
  - standby databases and tested backups;
  - zero-downtime deploys and instant rollbacks;
  - a model server that scales separately;
  - scheduled jobs that are idempotent;
  - alerts that reach the owner's phone;
  - written steps for when things break.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| I1 | **Render** for compute and Postgres, in the **Virginia (US East)** region (D13, `01` Q-DB4) | Managed standby failover, 7-day point-in-time recovery, built-in PgBouncer, private networking, cron jobs, and preview environments, with no servers to manage. |
| I2 | **Cloudflare in front** for DNS, TLS, the WAF and DDoS protection. API caching is **off**. | Free protection at the edge. |
| I3 | **Cloudflare R2** for object storage (private buckets, no egress fees) | Photos and models are served often. No egress cost. |
| I4 | **Off-site backups in AWS S3** (us-west-2) **with Object Lock** (compliance mode, 30-day retention) | A copy that survives the loss of a provider account or ransomware. |
| I5 | **A separate AWS account** for Rekognition (`07 §4.4`) and backups, inside an AWS Organization with the **AI services opt-out policy** | Least privilege, and the opt-out applies to every account in the organization. |
| I6 | **Infrastructure as code:** a Render Blueprint (`render.yaml`) plus scripted Cloudflare and AWS set-up (`infra/README.md`) | The whole environment can be rebuilt from the repository. |
| I7 | **One Docker image for the API and worker,** and one for inference (CPU PyTorch) | Small, consistent images. |
| I8 | **Migrations run as Render's pre-deploy command,** following the expand/contract rules (`01 §18`) | They run once per deploy, before new code gets traffic, and rolling back the code is always safe. |
| I9 | **Monitoring:** Sentry (errors and traces), Better Stack (uptime, logs, phone alerts), PostHog (product), Render metrics (infrastructure) | Free or cheap tiers, alerts on the owner's phone. |
| I10 | **Production deploys need a manual approval** (a GitHub environment rule). Staging deploys automatically on merge. | A one-person team still gets a review step. |
| I11 | **Every scheduled job is idempotent and safe to re-run** (`01 §10.1`) | At-least-once execution everywhere. |
| I12 | **A restore drill every month,** recorded in `ops/drills.md` | A backup that has never been restored doesn't count (`01 §17.2`). |

---

## 2. Topology

```
 phones ──HTTPS──► Cloudflare (DNS, TLS, WAF) ──► Render: api (web service, ×2–4)
                                                     │  private network
                                                     ├──► inference (private service, ×1–2)  ◄── R2: ml/models/*
                                                     ├──► Postgres (HA primary + standby, PgBouncer :6432)
                                                     └──► R2: u/* (photos), exports
 Render: worker (background worker) ── job loops: ops.job, provider events, notification sender/receipts
 Render: cron jobs ── partitions · retention · reconcile · batches · OFF import · USDA check · backups · sweeps
 external: Anthropic API · RevenueCat · Expo Push · Resend · AWS Rekognition · Open Food Facts export · AdMob (callback in)
 off-site: AWS S3 (Object Lock) ◄── nightly pg_dump (encrypted)
```

| Service | Render type | Size (launch) | Count | Purpose |
|---|---|---|---|---|
| `api` | Web service (Docker) | 1 CPU / 2 GB ($25) | **2** (autoscale 2–4 at 70% CPU, P2) | FastAPI behind Gunicorn with Uvicorn workers (2 per instance) |
| `inference` | Private service | 2 CPU / 4 GB ($85) | 1 (2 when p95 > 900 ms) | Gate, segmenter, components, classifier, portion and depth (`03 §2`, `04 §4`) |
| `worker` | Background worker | 1 CPU / 2 GB ($25) | 1 | `python -m app.worker`: async loops for jobs, the provider-event inbox, the notification sender and receipts |
| `cron-*` | Cron jobs | 512 MB – 4 GB, per job | — | §6 |
| `pg-prod` | Render Postgres | **2 CPU / 4 GB ($75) + HA standby**, 7-day point-in-time recovery, pooler on | 1 | `01` |
| Staging | The same services at the smallest sizes; Postgres 1 GB ($19), no HA | — | 1 each | §3 |

---

## 3. Environments

| | Local dev | Staging | Production |
|---|---|---|---|
| Runs on | `docker compose`: Postgres 17, MinIO (S3-compatible), Mailpit; inference runs locally | Render (a separate project), auto-deployed from `main` | Render, deployed with manual approval |
| Data | Seed script plus synthetic users (`scripts/seed_dev.py`) | Synthetic users only. **Never production data.** | Real |
| Anthropic | A personal dev key with a low spend limit | A staging key with a spend limit; evaluation runs use it | A production key with an organisation spend limit and alerts |
| RevenueCat / stores | Sandbox | Sandbox | Production |
| AdMob | Test ad units | Test ad units | Real units |
| Push | Expo (dev builds) | Expo (preview builds) | Expo (production builds) |
| Feature switches | All on | Mirror production, plus test switches | `/meta/config` |
| HA / point-in-time recovery | — | No HA, 3-day PITR | **HA, 7-day PITR** |

**Respecting the owner's preference:** Docker is never started on the owner's machine
without asking first (project memory). The local `docker compose` set-up is documented in
`infra/README.md` for when the owner chooses to use it.

---

## 4. The inference service (fixes F18)

- **Interface (internal only, on the private network):**
  `POST /internal/v1/analyze`, multipart: `image`, `capture` JSON, and optionally
  `depth` and `confidence` (`02 §5.5`).
  - **The response:** the gate probability, regions, top-5 classifications for each
    region, and portion candidates for each region and each tier.
  - **Authentication:** the `X-Internal-Auth` header (a shared secret), and the service is
    reachable only on Render's private network.
- **Loading models:**
  - at startup, read the serving rows of `ml.model_version` through a read-only database
    connection;
  - download each artifact from R2 `ml/models/<task>/<version>/`;
  - **check its sha256**;
  - load it with `torch.jit.load`;
  - **warm up** with 3 dummy inferences.

  `/ready` reports ready only after every task is loaded.
- **Hot reload:**
  - every 60 seconds, poll for a change in which version is serving;
  - load the new model next to the old one, then swap the reference atomically;
  - the old model is released once requests already using it have finished.

  This is how promotion and rollback reach every instance within 60 seconds (`03 §10.3`).
- **Runtime settings:**
  - `torch.set_num_threads(2)`;
  - `torch.inference_mode()`;
  - classifier inputs batched per request;
  - a limit of 3 requests at a time per instance (a semaphore), and a `503` beyond a
    queue of 10 waiting.
- **Capacity target:** about 4 analyses per second per 2-CPU instance at p95 ≤ 900 ms.
  This is measured in the load test (`14 §9`), and scaling is triggered when p95 goes
  above 900 ms.

---

## 5. Building and deploying

### 5.1 CI (`.github/workflows/ci.yml`, on every pull request into `main`)

1. **Backend checks:** `ruff`, `black --check`, `mypy`, `pytest` (with a Postgres 17
   service container), the **EXPLAIN plan tests** (`01 §13`), **`squawk`** on new
   migrations, migrations up/down/up (`01 §18`), and **`oasdiff breaking`** against
   `main` with the committed-`openapi.json` check (`02 §10`).
2. **Coach safety evaluations** (`05 §12.4`), only when `app/coach/**` or
   `content/safety/**` change. They use the staging Anthropic key.
3. **Mobile checks:** `tsc --noEmit`, `eslint` (with the literal-string and
   upgrade-gate rules), `jest`, and the generated-types freshness check.
4. **Security:** `pip-audit`, `npm audit --omit=dev` (fail on high or critical), and a
   Trivy scan of the images.

### 5.2 Delivery (`.github/workflows/deploy.yml`)

1. **On merge into `main`:** build `ghcr.io/<org>/carefity-api:<sha>` and
   `carefity-inference:<sha>`, then deploy **staging** with the Render API using those tags.
2. **Staging smoke test:** `/ready`, sign up, log a meal with a fixture recognition, and
   one coach message. A failure stops the pipeline.
3. **Production** waits for manual approval (I10), then deploys the same image tags. Render
   then:
   1. runs the **pre-deploy command** `alembic upgrade head` (I8). If it fails, nothing is
      deployed;
   2. starts the new instances;
   3. waits for `/ready`;
   4. shifts traffic over and drains the old instances. **No downtime.**
4. **Rollback:** redeploy the previous image tag. That's always safe, because every
   migration is backward-compatible with the previous code (`01 §18`).

### 5.3 Mobile

The `08 §13` pipeline: EAS Build, EAS Submit and EAS Update. Mobile releases are separate
from backend deploys. **The API must stay compatible with every app version above
`min_supported_version`** (`02 §9`).

---

## 6. Scheduled jobs

| Job | Schedule (UTC) | Runs on | Timeout | Notes |
|---|---|---|---|---|
| `ensure_partitions` | Daily 00:05 | Cron, 512 MB | 5 min | Creates partitions 3 months ahead; alerts if less than 60 days remain (`01 §14`) |
| `retention` | Daily 01:00 | Cron, 512 MB | 30 min | `01 §11.2`: batched deletes and partition drops |
| `pg_dump_offsite` | **Every 6 hours** (00:00, 06:00, 12:00, 18:00) | Cron, 2 GB | 60 min | `pg_dump -Fc` → `age` encryption → S3 with Object Lock (I4). Sets the off-site RPO at ≤ 6 hours (`00 §8`). Moves to hourly, or to logical replication, when the database is over 50 GB or the drill shows a dump takes more than 20 minutes. |
| `reconcile_billing` | Daily 03:30 | Cron, 512 MB | 30 min | `09 §5` |
| `notification_planner` | Every 15 min | Worker loop | — | `10 §4.1` |
| `notification_sender` / `receipts` | Every 1 min / 15 min | Worker loop | — | `10 §4.2–4.3` |
| `provider_event_processor` | Every 5 s | Worker loop | — | `09 §4.2` |
| `job_runner` | Continuous | Worker loop | Per job | `01 §10.1` (deletes, exports, plan generation, InBody, summaries) |
| `weekly_review_submit` | Sunday 22:00 | Cron, 1 GB | 30 min | Builds metrics; submits the Batch API jobs (`05 §10`) |
| `batch_collect` | Every 15 min | Worker loop | — | Collects finished batches and writes the results idempotently |
| `checkin_text_submit` | Daily 20:00 | Cron, 1 GB | 20 min | Pro check-in texts for the next day, through the Batch API |
| `off_import` | Sunday 03:00 | Cron, **2 CPU / 4 GB** | 90 min | `03 §7.1` |
| `usda_release_check` | Monthly, 1st, 04:00 | Cron, 2 GB | 60 min | Imports and runs the label-map check if there's a new release (`03 §6.1`) |
| `object_orphan_sweep` | Sunday 05:00 | Cron, 512 MB | 60 min | `01 §10.2` |
| `stuck_job_reaper` | Every 5 min | Worker loop | — | Re-queues jobs whose worker died (`01 §10.1`) |
| `recognition_weekly_report` | Monday 06:00 | Cron, 1 GB | 30 min | `03 §11` |
| `ai_cost_daily` | Daily 00:30 | Cron, 512 MB | 10 min | `05 §13.3`, `13 §4` |

**Every cron job writes its result** (`started_at`, `finished_at`, rows affected, status)
as an `ops.job` row with `kind = 'cron:<name>'`. **An alert fires if a daily job hasn't
succeeded in 26 hours.**

---

## 7. Monitoring and alerts (I9)

- **Logs:** JSON from `structlog` (request ID, route, status, latency, user ID, never
  bodies, `02 §12.2`), sent to Better Stack through a Render log stream. **Kept for 30
  days.**
- **Traces:** Sentry performance monitoring, sampling 10% of API transactions and 100% of
  errors. It covers database spans and outbound calls to Anthropic and inference.
- **Uptime:** Better Stack checks `https://api.<domain>/v1/health` every minute from 3
  regions, and a synthetic `GET /meta/config` every 5 minutes.

**Alerts** (to the owner's phone through the Better Stack app, and to email):

| Alert | Threshold |
|---|---|
| API down | 2 consecutive failed checks |
| API 5xx rate | > 2% for 5 minutes |
| API p95 latency | > 1 s for 10 minutes (reads) |
| Inference p95 | > 900 ms for 10 minutes |
| Postgres | CPU > 80% for 15 minutes; connections > 80%; replication lag > 10 s; disk > 75%; a transaction open > 60 s; transaction-ID age > 1 billion (`01 §17.5`) |
| Dead jobs | Any |
| Provider-event backlog | More than 100 pending, or older than 10 minutes |
| A daily cron job not run | 26 hours |
| AI cost | 80% of the daily forecast; a per-user cap reached by more than 1% of active users (`05 §13.3`) |
| Push failures | > 5% in an hour |
| Prompt-prefix mismatch (`05 §4.2`) | Any in production |
| Safety events | Daily digest; immediately for `self_harm` volume spikes (5× the 7-day average) |

**Weekly review (30 minutes, every Monday):**
- the top 10 queries in `pg_stat_statements` (`01 §13`);
- the Sentry top issues;
- AI cost per feature;
- whether any alerts were noisy and need tuning.

---

## 8. Runbooks (in `ops/runbooks/*.md`, each one screen long)

| Situation | Steps |
|---|---|
| A bad deploy | 1. Render → redeploy the previous image tag (§5.2). 2. If a migration was involved, it's backward-compatible, so leave it. 3. Write a post-incident note. |
| A bad model | `scripts/model_rollback.py <task>`: one transaction (`01 §6.1`). Inference reloads within 60 s. Confirm on the recognition dashboard. |
| Database failover | Automatic (Render HA, under a minute). Check: the API's 5xx rate goes back to normal, there's no growing replication lag on the new standby, and the jobs resume. |
| Point-in-time restore (data corruption, bad backfill) | 1. **Stop the worker.** 2. Restore from point-in-time recovery to a new database at time T−1 minute (Render dashboard). 3. Compare the affected tables. 4. Either repair the rows by script from the restored copy into production, or switch the API's `DATABASE_URL` to the restored database (the whole database). 5. Restart the worker. 6. Write a post-incident note. |
| Region or provider outage (Render Virginia down for a long time) | 1. Status page notice. 2. Create Postgres in another Render region (or AWS RDS) and restore the latest S3 dump (RPO ≤ 6 hours: **the documented region-level exception in `00 §8`**). 3. Deploy the services from `render.yaml` into the new region. 4. Change Cloudflare DNS. **Target: within 4 hours at launch scale.** |
| Anthropic outage | Nothing to do: the coach is degraded by design (`05 §15`). Post a status notice if it lasts more than 15 minutes. If it lasts more than an hour, turn off `features.recognition_fallback` to stop the error noise. |
| RevenueCat outage | Purchases still complete in the stores. `/billing/refresh` fails and entitlements catch up when the webhooks resume. Reconciliation runs afterwards. |
| R2 outage | Photos and exports are unavailable, and model hot reload pauses (models already in memory keep serving). Everything else works. |
| A leaked secret | Rotate it at the provider → update the Render environment group → redeploy. For JWT keys: add a new `kid`, remove the leaked one, and **all sessions sign in again** (only for that key). Write an audit entry and a post-incident note, and assess breach notification (`12 §11`). |

**Severity levels:**
- **SEV1:** data loss or exposure, or the whole app down. Respond immediately; assess
  user and regulator notification (`12 §11`).
- **SEV2:** a core feature broken (logging, sign-in, purchases). Respond within 1 hour.
- **SEV3:** a degraded feature. Respond the next working day.

---

## 9. Costs (Render list prices, checked 2026-11-02; re-check before committing)

### 9.1 At public launch (about $330 a month, `00 §12`)

| Item | Monthly |
|---|---|
| Render Professional workspace | $25 |
| `api` 2 × (1 CPU / 2 GB) | $50 |
| `worker` 1 CPU / 2 GB | $25 |
| `inference` 2 CPU / 4 GB | $85 |
| `pg-prod` 2 CPU / 4 GB **+ HA standby** | ~$150 |
| Postgres storage, cron minutes, R2 storage beyond the free 10 GB, S3 backups, Rekognition | ~$10 |
| Apple developer ($99/year), domain | ~$10 |
| Cloudflare, Sentry, Better Stack, PostHog, Resend, RevenueCat | $0 (free tiers) |
| **Total** | **≈ $330–355** |

### 9.2 Other stages

| Stage | What changes | Monthly |
|---|---|---|
| Development (now) | Staging only: `api` $7, `inference` 1 CPU / 2 GB $25, `worker` $7, Postgres 1 GB $19 | **≈ $60** |
| Closed beta | Production without HA ($75 Postgres), 1 `api` instance | **≈ $180** |
| About 20k daily users (illustrative) | `api` 3 × 2 CPU / 4 GB, `inference` 2 ×, Postgres 4 CPU / 16 GB with HA, paid Sentry and Better Stack tiers | **≈ $1,100–1,300** |

**Free tiers end as usage grows:**
- PostHog: above 1M events a month;
- Resend: above 3,000 emails a month;
- RevenueCat: above $2,500 a month in revenue (then 1%);
- Sentry: above 5,000 errors a month.

`13 §2` turns these thresholds into the per-user cost model.

---

## 10. Security operations

- **Cloudflare:**
  - TLS "Full (strict)";
  - the free managed WAF rules;
  - a rate-limiting rule on `/v1/auth/*` (a second layer behind `02 §8`);
  - **Bot Fight Mode off for the API host**, because it can block legitimate mobile
    clients;
  - `/webhooks/admob-ssv` allowed through the WAF.
- **Network:** `inference` is reachable only on the private network. Postgres is reached
  only through Render's internal connection string, and external access is restricted to
  the owner's IP for administration.
- **Secrets:** Render environment groups per environment.

  | Secret | Rotation |
  |---|---|
  | JWT keys | Every 90 days (`02 §4.1`) |
  | Webhook secrets, API keys | Yearly, and immediately if anyone with access leaves |
  | Off-site backup encryption key (`age`) | Kept **offline** by the owner, plus one sealed copy |

- **AWS:**
  - an Organization with the AI services opt-out policy (I5);
  - an IAM user limited to `rekognition:DetectModerationLabels`;
  - a backup role that can only `PutObject` to the backup bucket, which has Object Lock;
  - root accounts with hardware-key MFA.
- **Dependencies:** Dependabot (weekly), `pip-audit` and `npm audit` in CI, Trivy on the
  images.
- **Admin access to production data:** only through `scripts/admin_session.py`, which
  writes `ops.audit_log` (actor, reason) before opening a read-only `app_readonly` session
  (`01 §16.1`, `12 §9`).

---

## 11. The monthly restore drill (I12)

1. Download last night's encrypted dump from S3 and decrypt it with the offline key.
2. `pg_restore` into a fresh Render Postgres in staging.
3. Run `scripts/verify_restore.py`:
   - the schema matches `alembic heads`;
   - row counts per table are within 1% of production's values at dump time (recorded by
     the dump job);
   - 20 random users' data is internally consistent (each day summary equals the sum of
     its meals; each entitlement agrees with its subscription).
4. Point a staging API at the restored copy, and run the smoke test (§5.2).
5. Record the date, the dump size, how long the restore took, and the results in
   `ops/drills.md`. **Two failed drills in a row are a SEV2.**

---

## 12. When to move up a size, or to AWS

**Scale up within Render** when any of these hold:
- the database's CPU averages more than 60% at peak for a week;
- its memory cache hit ratio is below 99%;
- storage is above 70%;
- the API's p95 is over target for a week at 4 instances.

**Move to AWS** (RDS Multi-AZ or Aurora, ECS Fargate, CloudFront) when **any** of these
hold:
1. a regulator or contract needs features Render can't provide: a HIPAA BAA, customer
   keys, a specific data region;
2. a recovery point under 5 minutes across regions becomes a requirement;
3. the Render cost at scale is more than 1.5 times the AWS equivalent for 3 months;
4. Render limits block growth (connections, instance sizes).

The migration plan, written when a trigger fires:
- restore the logical dump into AWS, or better, set up logical replication;
- dual-run;
- change DNS;
- watch closely for 72 hours.

---

## 13. Repository layout

```
render.yaml                         # Render Blueprint: all services, cron jobs, env groups (I6)
infra/README.md                     # Cloudflare, R2, AWS org/IAM/S3 Object Lock, Rekognition, Resend DNS — scripted steps
backend/Dockerfile.api · backend/Dockerfile.inference
docker-compose.yml                  # local dev (Postgres 17, MinIO, Mailpit) — never auto-started
.github/workflows/ci.yml · deploy.yml · evals-weekly.yml
ops/runbooks/*.md · ops/drills.md
backend/scripts/admin_session.py · model_rollback.py · verify_restore.py · seed_dev.py
```

---

## 14. Acceptance criteria

| Item | Accepted when |
|---|---|
| Zero-downtime deploys | A k6 load at 50 requests per second through a production-like deploy on staging: 0 failed requests |
| Failover | A Render HA failover test on a staging HA database (or the provider's documented test), with 5xx back to normal within 2 minutes |
| Restore | The first restore drill succeeds, recorded in `ops/drills.md`, before launch |
| Rebuild | A new staging environment created from `render.yaml` plus `infra/README.md` in under 2 hours, from an empty Render account |
| Alerts | Each alert in §7 fired at least once on staging (synthetic triggers) and reached the owner's phone |
| Inference split | `api` has no PyTorch in its image. `inference` serves at ≥ 4 analyses per second at p95 ≤ 900 ms in the load test. |

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why Render and not AWS from day one?"**
A: One person can't safely run Multi-AZ RDS, ECS, IAM, VPCs and CI from scratch while
building the product. Render provides the reliability features that matter (standby
failover, point-in-time recovery, pooling, private networking, zero-downtime deploys) as
managed services. The move to AWS is defined by triggers, not by fashion (§12).

**Q: "If Render has point-in-time recovery, why also back up to S3?"**
A: Point-in-time recovery protects against our own mistakes inside the provider. It
doesn't protect against losing the provider account, a regional disaster, or ransomware.
An encrypted, write-once copy at a different provider does, and the monthly drill proves
it can be restored (I4, §11).

**Q: "Why split inference into its own service?"**
A: PyTorch models are memory-heavy and CPU-bound. Inside the web process, one slow
inference blocks request threads, and every web worker carries its own copy of every
model. Separately, each part scales and fails on its own (F18).

## COMMON MISTAKES

- **Running migrations at app startup.** With several instances they race. Use the
  pre-deploy command (I8).
- **A migration the previous code can't run against.** Rollback becomes impossible
  (`01 §18`).
- **Copying production data into staging "to test something"** (§3).
- **Alerting on everything.** The owner learns to ignore the phone. Every alert in §7 has
  an action.
- **Keeping the backup decryption key in the same place as the backups** (§10).
- **Cron jobs that aren't idempotent,** or have no "hasn't run" alert (I11, §6).
- **Turning on Cloudflare bot protection for the API host** (§10).

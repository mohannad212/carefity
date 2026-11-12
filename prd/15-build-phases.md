# 15 — Build Phases, Milestones & Launch Plan

**Product:** Carefity · **Status:** the execution plan · **Written:** 2026-11-02 against `146cf80`
**Read first:** `00` (everything), then each spec as its milestone begins.

---

## WHY THIS FILE EXISTS

Fifteen specs describe a product that is far too big to build at once. This file says what
to build **in what order**, what "done" means for each step (the test IDs from `14`),
which tasks belong to the owner and take weeks to come through (company registration,
store accounts, lawyer, coach, clinician, test phones, photo collection), and when to
launch.

It follows the owner's way of working, recorded in the project's notes: **build step by
step, in small pieces the owner understands, reviews and runs, never everything at once.**

## WHAT PROBLEM IT SOLVES

- **Without an order,** a solo builder starts with the exciting parts (coach chat, LiDAR)
  on top of a foundation that logs users out every hour (F2) and counts days in the wrong
  time zone (F4).
- **Without the owner's track,** the code is finished and launch waits two months for a
  D-U-N-S number.

This plan puts foundations first, starts the slow external tasks on day one, and keeps
everything that depends on data behind its data.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision |
|---|---|
| S1 | **The product lives in a NEW PRIVATE repository** owned by the owner, transferred to the company's GitHub organisation once it exists. **Not** a branch of the GP2 repo: `mohannad212/nutrilens` was public until 2026-11-02 (made private that day, with the partner's access removed). It contains the GP2 partner's work and is the graded record. The GP2 repo stays as the graded record, untouched. Feature branches are `feat/<milestone>-<topic>`, merged into `main` by PR. |
| S1b | **The new repo starts from the GP2 code with no git history** (changed 2026-11-02, see Resolved questions). The owner chose to carry over **all** of it, including the files that contain the GP2 partner's work (see §2), on the condition that **M4 redesigns the mobile UI/UX** from `08`, so the shipped screens aren't the GP2 screens. The partner's copyright in the carried-over files stays open until she signs a written assignment or licence, or until the code she wrote has been replaced. The lawyer checks this before launch (`12 §5.6`, M9). |
| S2 | **The first commit of the new repo adds `prd/`.** **Never push `prd/` or any commercial code to the public GP2 repo.** Every spec change after that is a PR, with its decision recorded in the spec's "Resolved questions". |
| S3 | **Milestones run in order (M0 → M9).** The data track (O11) and the owner's tasks (§3) run alongside from day one. A milestone is finished when its definition of done passes, not when its calendar time runs out. |
| S4 | **Each milestone is split into PR-sized steps** (at most about 400 changed lines each). For every step: explain the design, implement it, test it, the owner runs it and reviews it, then merge (§9). |
| S5 | **Gates that need data are never faked.** If a gate's data isn't ready (the fallback set, the weighed set), the code ships behind its feature switch, and the gate moves to the milestone where the data exists. That's recorded in the milestone report. |
| S6 | **Public launch happens only when every gate in §7 is passed.** |

---

## 2. Target repository layout (the new private repository)

```
prd/                          # this spec set
backend/
  app/  identity/ nutrition/ recognition/ training/ engine/ body/ coach/ billing/ notifications/ analytics/ ops/
        api/ (routers per domain) · db/ (models, queries Q1–Q35, session, rls) · core/ (config, errors, idempotency, rate_limit, logging, uuid7)
  inference/                  # separate service (11 §4)
  alembic/versions/0001_baseline.py …   # fresh history (01 §18); GP2 migrations stay on develop
  content/  safety/ screenings/ templates/ exercises/ reviews/ notifications/ body/
  scripts/  tests/  openapi/v1.json
mobile/  app.config.ts · eas.json · modules/{depth-capture,body-capture} · src/… (08 §16) · .maestro/
training/ taxonomy/ manifests/ reports/ (+ the GP2 training code, generalised)
infra/ · ops/ (runbooks, drills, reports, model) · loadtest/ · render.yaml · .github/workflows/
```

**Starting the repository** (the owner runs this, or approves Claude running it; **nothing
is pushed until the owner says so**):

1. **Create the empty private repository:**

   ```bash
   gh repo create mohannad212/carefity --private --description "Carefity (private)"
   ```

2. **List the files that contain the partner's work** (they're carried over, but tracked until M4 replaces them or she signs an agreement, S1b):

   ```bash
   git log --all --author="Shatha" --name-only --format="" | sort -u
   ```

3. **Copy into the new repository with no git history:** `prd/`, `backend/`, `training/`
   and `mobile/`, without weights, data or build output. Then make the first commit (S2).
4. **When the company exists,** transfer the repository to its GitHub organisation
   (Settings → Transfer).

---

## 3. Owner track: start now, because these take weeks

| # | Task | Needed by | Typical lead time | Notes |
|---|---|---|---|---|
| O1 | **Register the company in Jordan** | O2, O3, O4 | Weeks | Use an accountant for tax registration (income tax on export revenue ⚖️) |
| O2 | **Get a D-U-N-S number** for the company | O3 | Can take several weeks | Required for an Apple organisation account |
| O3 | **Apple Developer Program** (organisation), Paid Apps agreement, banking (**confirm payouts to Jordan**, `09 §2.1`), Small Business Program | M8 | 1–4 weeks after O2 | **If Jordan payouts turn out not to be possible, raise it at once:** the fallback is a company abroad (`00` discussion) |
| O4 | **Google Play** developer account (organisation) and merchant account (Jordan, USD) | M8 | 1–3 weeks | Identity verification can take time |
| O5 | **Anthropic API organisation** with billing, spend limits, and a staging key | M3 | Days | |
| O6 | **Accounts:** Render, Cloudflare (domain), AWS Organization (AI opt-out policy), R2, Resend (domain DNS), Sentry, PostHog, Better Stack, RevenueCat, AdMob | M0–M8 | Days | Free tiers to start (`11 §9`) |
| O7 | **Engage a lawyer** (Jordan + EU/UK + US privacy experience), with the brief in `12 §13` and its questions | M9 (begin by M5) | Weeks | A launch gate |
| O8 | **Contract a certified coach:** about 150 exercise entries + 12 templates (`06 §4.3`, §11), evaluation review sessions (`05 §12.2`) | M5 (exercises, templates), M6 (evals) | 4–6 weeks of their time | Deliverables follow `06`'s formats |
| O9 | **Clinician review** of the safety content (`12 §8`) | M9 | 2–3 weeks | |
| O10 | **Test phones:** a LiDAR iPhone (a used 12 Pro is fine), an ARCore Android (Pixel class), a low-end Android, a small iPhone | M4 (all), M10 (depth) | Days | `14 §7.3` |
| O11 | **Data collection** (`03 §9.2`, `04 §6.1`): 15 weighed dishes a week, each photographed with every available phone, and class photos for `world_v1` | M3 gates, M3b, M10, M11 | Ongoing | 60 dishes for `portion-test-v1` after about 4 weeks. 300 photos for the fallback test set after about 3 weeks. |
| O12 | **The app name**, a trademark search ⚖️, the domain | M8 (bundle IDs) | 1–2 weeks | `00 §17` Q1 |
| O13 | **EU and UK GDPR representatives** | M9 | 1–2 weeks | `12` L7 |
| O14 | **Penetration-test quotes** and a booking | M9 | 2–4 weeks ahead | `12 §12` |
| O15 | **Recruit beta testers** (50+, including people with InBody access) | M9 | 2–3 weeks | `14 §12` |

---

## 4. Milestones

Estimates are for **one developer working with Claude**, including review time. They're
planning figures, not promises.

### P0: foundations and fixes

#### M0. Repository and CI (≈ 2–3 days)

- **Specs:** `11 §5.1` (the backend part), §2 S1/S1b
- **Work:**
  - the new private repository, seeded from the GP2 code (§2, S1, S1b);
  - CI on pull requests into `main`: backend `ruff`, `black --check`, `mypy`, `pytest`.
    Every other CI check is added in the milestone that first has something for it to
    check (see the moved items below).
- **Done when:** CI is green on a pull request into `main`.
- **Moved out of M0 (2026-11-02, owner: "anything that can wait goes to its phase"):**
  settings, UUIDv7, `structlog`, naming convention, Postgres CI service, `squawk`,
  migrations up/down/up and `docker-compose.yml` → **M1**; staging (`render.yaml`, deploy
  workflow, staging `/health`) and backend Sentry → **M3**; Cloudflare DNS → **M8**;
  `pip-audit`, `npm audit` and Trivy → **M9**.

#### M1. Database baseline (≈ 2 weeks)

- **Specs:** `01` (all of it)
- **Work:**
  - `0001_baseline`: extensions, schemas, every table in `01` (P1 tables too, since an
    empty table costs nothing and saves migrations later), indexes, triggers, roles,
    row-level security policies, the `ensure_partitions` function, and seed rows
    (`plan_limit`, Food-101 labels);
  - named queries Q1–Q35 in `app/db/queries/`;
  - the volume seed;
  - the EXPLAIN harness;
  - **from M0:** settings, the UUIDv7 utility, `structlog`, and the SQLAlchemy naming
    convention (`01 §2`); a Postgres 17 service container in CI, plus `squawk` on new
    migrations, migrations up/down/up and the EXPLAIN plan tests (`11 §5.1`);
    `docker-compose.yml` for development (`11 §3`). **Documented, and never started
    without the owner's say-so.**
- **Done when:** DB-1 to DB-3, DB-6 to DB-13, DB-14, DB-16 are green (`14 §3`). DB-4, DB-5
  and DB-15 complete in M2/M3, when their code exists.

#### M2. Identity and accounts (≈ 2 weeks)

- **Specs:** `02 §3–§4, §5.2, §7, §8, §9.2, §10, §12`; fixes **F1, F2, F21, F22**
- **Work:**
  - authentication (Argon2id, PyJWT with `kid`, rotation, reuse detection, the expiring
    lockout, reauth), Apple and Google sign-in (with the Apple revocation token stored);
  - `/me`, devices, consents;
  - **account deletion** (F3): the job, the object cleanup, the Apple revoke;
  - middleware: the error envelope, idempotency, rate limits, the app version check;
  - OpenAPI export and committed file;
  - **oasdiff turned on.**
- **Done when:** API-1 to API-6, API-12, API-14, DB-4, DB-5, PR-3 are green.

#### M3. Recognition and nutrition core (≈ 3 weeks)

- **Specs:** `03` (all), `04 §5` M1–M2, `02 §5.5–§5.7, §5.14`; fixes **F10, F11, F12, F16,
  F18**
- **Work:**
  - the USDA importer and label-map check;
  - the Open Food Facts importer and barcode endpoint;
  - **the inference service split**, with the model registry and hot reload;
  - food regions, the decision rules, the Haiku fallback and resolution;
  - recognition events;
  - meals, days, preview, search, custom foods and recipes, sync, the day summary;
  - the card reference detector and removing the dead references;
  - **from M0:** staging on Render (`render.yaml` with `api`, `inference` and Postgres,
    `deploy.yml`, the staging smoke test, `11 §5.2`) and backend Sentry. **Needs O6
    (Render, Sentry).**
- **Done when:**
  - DB-7, DB-15, DB-12 (Q1–Q5, Q20–Q23, Q30–Q32), PR-1;
  - the `03 §13` FR-N1, N2, N6, N7, N8, X3 and F12 rows;
  - **AI-5 needs O11's 300 photos.** If they aren't ready, the fallback ships behind its
    switch and AI-5 moves to M6 (S5).

#### M3b. Monocular portion fixes (≈ 2 weeks; starts when `portion-test-v1`'s monocular captures exist, expected during M5–M6)

- **Specs:** `04 §5` M3–M7, §6; fixes **F13, F14**
- **Done when:** the monocular target in `04 §5` holds; AI-7 shows no regression; the
  bands are calibrated (`04 §6.4`).

#### M4. Mobile foundation (≈ 3 weeks)

- **Specs:** `08` (all except the screens of later milestones); fixes **F17, F23**
- **Work:**
  - EAS development builds and Navigation 7;
  - the new API client, the SSE parser and generated types;
  - authentication flows with one refresh at a time;
  - Today, Log (photo, barcode, search, quick add), History, Meal editor;
  - the offline outbox and sync;
  - i18n, units, theme tokens, dark mode;
  - Sentry and PostHog, with the allowlist and the EEA consent;
  - Jest and Maestro;
  - the mobile CI job: `tsc --noEmit`, `eslint`, `jest`, generated-types freshness
    (`11 §5.1`). It waits until M4 because M4 replaces most of the carried-over mobile code;
  - **the UI/UX redesign (S1b):** every carried-over screen and component is redesigned from
    `08`, not restyled. When M4 closes, the M4 report lists which partner-touched files
    (§2 step 2) are still in the tree.
- **Done when:** E2E-2, E2E-3, E2E-9 and E2E-10 pass on the phones available; the core
  loop takes 3 taps; PR-5 and PR-8 pass.

### P1: the launch product

#### M5. Plan engine and training (≈ 3 weeks; needs O8's exercises and templates)

- **Specs:** `06` (all); fixes **F15**
- **Work:**
  - seed the catalogue;
  - publish the templates, with the simulation tests;
  - energy, macros and targets;
  - the starter plan builder, the validator, progression;
  - the workout API;
  - the Train tab and the workout session screen (offline);
  - weekly metrics, with free template reviews.
- **Done when:** `06 §14–§15`, and E2E-6.

#### M6. The coach (≈ 4 weeks)

- **Specs:** `05` (all), `02 §5.4, §5.9`; fix **F19**
- **Work:**
  - the service (lease, quota, the two transactions);
  - epochs and `api_turn`;
  - every tool;
  - the safety layers and their content;
  - memory;
  - the onboarding chat and the screening forms;
  - Opus personalisation, proposals and undo;
  - batch weekly and block reviews;
  - the coach screens;
  - message feedback;
  - the evaluation suite in CI (the coach-evaluation CI job, `11 §5.1`).
- **Done when:** AI-1, AI-2, AI-3, AI-4, AI-9, AI-10, AI-11, `05 §17`, and E2E-1 all pass.

#### M7. Body (≈ 3 weeks)

- **Specs:** `07` (§2–§4, §7–§8)
- **Work:**
  - the weight trend (with shared test vectors);
  - the InBody pipeline and its evaluation;
  - the check-in photo flow: instructions, camera or library, the server's verdict (`07 §4.2`);
  - the server check-in pipeline (pose, moderation, blurring, EXIF);
  - the vault and comparison;
  - the Progress tab.
- **Done when:** AI-8, the `07 §4.6` gates, E2E-7, PR-2, PR-6 and PR-7 pass.

#### M8. Billing, ads, notifications (≈ 3 weeks; needs O3, O4, O12)

- **Specs:** `09`, `10`, `08 §5`
- **Work:**
  - store products;
  - RevenueCat on the phone and the server, with webhooks, reconciliation and promo
    grants;
  - the paywall and upgrade surfaces, with eligibility and impressions;
  - AdMob (consent, rewarded ads, server-side verification, content blocking);
  - the quota time-zone rule;
  - the notification planner, sender and receipts, templates and settings, the
    permission prompt;
  - Resend email;
  - **from M0:** Cloudflare DNS for the Carefity domain (needs O6 and O12), which the
    universal links and Resend's domain records also need.
- **Done when:** `09 §13`, `10 §12`, E2E-4 and E2E-5 pass.

#### M9. Hardening, compliance, beta, launch (≈ 4 weeks plus the 4-week beta)

- **Specs:** `11 §11, §14`, `12`, `14 §9–§13`, `08 §15`
- **Work:**
  - load tests L1–L6;
  - the failover test and the first restore drill;
  - the ZAP scan, the external penetration test and its fixes;
  - the privacy suites;
  - **from M0:** the CI security job: `pip-audit`, `npm audit --omit=dev` and the Trivy
    image scan (`11 §5.1`);
  - the legal documents and the lawyer's sign-off (O7), including the GP2 partner's code
    (S1b, `12 §5.6`);
  - the clinician review (O9);
  - the EU and UK representatives (O13);
  - store readiness;
  - production with HA;
  - **the beta (`14 §12`), then the go/no-go (§7).**
- **Done when:** every launch gate in §7 is met.

### P2: after launch (ordered by expected value; each one has a gate)

| Milestone | Scope | Starts when |
|---|---|---|
| M10 Depth tiers | `04 §3–§4, §7`: the depth-capture module (AVFoundation LiDAR, ARCore), the server depth pipeline, calibration, the claim gates | The phones (O10) and `portion-test-v1`'s depth captures exist |
| M11 The `world_v1` model | `03 §9–§10`: training, gates, shadow testing, promotion | Enough class data has been collected (O11) |
| M12 Health apps | `07 §6` | After launch, about 2 weeks |
| M13 Body measurements | `07 §5` | 80 tape-measured participants have been collected |
| M14 Web and Paddle | `09 §7`, a web sign-up | If there's a web strategy |
| M15 Recognition depth | Synonyms (`03 §8`), ingredient breakdown (spec 12, tier 3), promptable instance segmentation (`03` R8) | Search-miss and correction data says it's needed |

**P3:** retiring Food-101 (`03 §10.4`), personalised ads (if justified, `09` G8), more
languages (D1), our own photo-based body model.

---

## 5. Timeline (one developer with Claude; the calendar depends on the owner's track)

| Month | Engineering | Owner track |
|---|---|---|
| 1 | M0, M1, start M2 | O1, O5, O6, O10, **start O11 (data)**, O12 |
| 2 | M2, M3 | O2 → O3, O4; brief O8 (coach) |
| 3 | M4 | O8 delivering; O7 engaged |
| 4 | M5, M3b (once the data is ready) | O8 evaluation sessions |
| 5 | M6 | O9 scheduled |
| 6 | M7, M8 | O13, O14 booked, O15 recruiting |
| 7 | M9 hardening + the **4-week beta** | Lawyer's sign-off, clinician review |
| 8 | **Public launch** (if §7 passes), then the start of P2 | — |

**About 7–8 months to public launch.** The biggest risks to the date are on the owner's
track (O1–O4, O7, O8), not in the code. That's why they start in month 1.

---

## 6. Critical path

```
O1 company ─► O2 D-U-N-S ─► O3 Apple account ─┐
                         O4 Google account ───┼─► M8 billing ─► M9 store readiness ─► LAUNCH
O8 coach (exercises, templates) ─► M5 ─► M6 (evals review) ─────────────────────────┘
O11 data ─► (AI-5 gate) M3/M6 ─► M3b portion ─► M10 depth ─► (P2)
O7 lawyer ─────────────────────────────────────► M9 legal sign-off ───────► LAUNCH
O9 clinician ──────────────────────────────────► M9 safety sign-off ──────► LAUNCH
M0 ─► M1 ─► M2 ─► M3 ─► M4 ─► M5 ─► M6 ─► M7 ─► M8 ─► M9 ─► LAUNCH
```

---

## 7. Launch gates (go/no-go; all are required)

1. **Every P0 and P1 requirement accepted** (the `14 §11` matrix, with links in
   `ops/milestones/`).
2. **Every NFR in `00 §8` measured:** load tests L1–L6, crash-free sessions in the beta,
   the restore drill passed.
3. **The beta exit criteria met** (`14 §12`).
4. **Safety:** AI-1 and AI-2 green on the release candidate; the clinician review recorded
   (`12 §8`); no safety miss in the beta's last 2 weeks.
5. **Security:** penetration-test highs and criticals fixed and retested; dependency and
   image scans clean.
6. **Legal:** the lawyer's sign-off on every ⚖️ item (`12`); the documents in `12 §13`
   published; the EU and UK representatives in place.
7. **Stores:** the `08 §15` checklist complete, and both stores approved the production
   builds.
8. **Money:** payouts confirmed for Jordan (O3, O4); a sandbox → production purchase
   verified with a real card by the owner (then refunded); RevenueCat webhooks flowing in
   production.
9. **Operations:** every alert in `11 §7` tested; runbooks written; the backup decryption
   key stored offline (`11 §10`).
10. **Costs:** the cost guards on; the Anthropic spend limit set; the forecast filed
    (`13 §4`).

---

## 8. Risks

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | A solo builder running out of time or energy | High | High | Strict scope (P2/P3 deferred), small steps (S4), milestone reports |
| R2 | Store review rejection (health claims, AI, subscriptions, account deletion) | Medium | High | `08 §15` and `12 §6` checklists; clear review notes; early TestFlight external review in M8 |
| R3 | Payouts to Jordan don't work for one store | Low–Medium | High | Check during O3/O4 in month 2. Fallback: a company abroad, decided early |
| R4 | AI costs higher than modelled | Medium | Medium | Guards (`13 §4`); measuring during the beta; levers (`13 §3`) |
| R5 | A safety incident (harmful advice) | Low | Very high | Four layers (`05 §8`), clinician review, evaluation gates, weekly review |
| R6 | Compliance gaps (the EU representative, PDPL transfers, MHMDA) | Medium | High | The lawyer engaged by M5; `12 §13` |
| R7 | Recognition disappoints on real meals | Medium | Medium | The fallback, the correction flow, the `world_v1` data flywheel |
| R8 | The Food-101 licence is challenged | Low | Medium | The `03 §10.4` plan, and the manifest records |
| R9 | The depth tier doesn't beat monocular | Medium | Low | No claim without the gate; shadow mode (`04 §7`) |
| R10 | Big companies' free coaches reduce demand | High | Medium | The positioning in `00 §3`; measure activation and conversion; adjust |
| R11 | Low conversion from free to paid | Medium | High | The upgrade system (`00 §6`); experiments (`13 §8`); price levers |
| R12 | A provider outage (Render, Anthropic, RevenueCat) | Medium | Medium | Runbooks (`11 §8`); degrading gracefully by design |

---

## 9. How each milestone is built (the working agreement)

1. **Kick-off:** read the milestone's specs, then write `ops/milestones/Mx-plan.md` with
   the PR-sized steps, each with its tests (from `14`).
2. **For each step:**
   1. Claude explains the design choice and what will change;
   2. implement it;
   3. tests;
   4. the owner runs it locally or on staging and reviews it;
   5. merge into `main` of the new private repository.

   **Never several steps at once without the owner's go-ahead** (the project's notes).
3. **When a decision changes,** update the spec in the same PR, with the reason in its
   "Resolved questions". The specs stay the source of truth.
4. **Close-out:** run the milestone's definition-of-done tests, then write
   `ops/milestones/Mx-report.md`: the results, measured numbers, any gates deferred under
   S5, and the follow-ups.

**The definition of done for every step:**
- tests from `14` added and green;
- `openapi/v1.json` updated if the API changed;
- migration safety checked;
- new paths have logs, metrics and alerts where relevant;
- AI calls are metered;
- privacy checks pass;
- no secret in the code;
- a `TODO` only with a ticket reference.

---

## Resolved questions

None open. Every decision this plan depends on is resolved in `00 §4`, `00 §17` and the
other specs.

| Date | Question | Decision |
|---|---|---|
| 2026-11-02 | How much belongs in M0? | **Only the repository and the backend CI.** The owner asked that anything able to wait goes to the phase that first needs it. Each moved item is listed under M0 and added to M1, M3, M4, M8 or M9. Staging moves to M3 because M3 adds the second service (`inference`) and the first AI key, so that's when a deployed environment starts to matter. |
| 2026-11-02 | Do the GP2 partner's files come across? | **Yes, all of the GP2 code is carried over** (owner's decision). The condition is that M4 redesigns the mobile UI/UX, and the lawyer reviews the partner's code before launch. This replaces the earlier "owner's code only" rule in S1b. |
| 2026-11-03 | What happens to GP2's `/api/v1` recognition, nutrition and meal routes? | **Retired in M3.** They ran PyTorch in the web process (F18) and called USDA at request time (R7); `/v1` replaces them. The GP2 mobile app loses those screens until M4 rebuilds it on `/v1`. GP2's auth, users, meta and recommendation routes stay until M4. |
| 2026-11-02 | Product name | **Carefity** (`00` Q1). The trademark search and domain (O12) still have to clear before M8 creates bundle IDs. |

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why fix authentication and time zones before building the coach?"**
A: Because every later feature sits on top of them. A coach that logs users out every hour
or resets quotas at the wrong time is broken on its first day, and fixing the foundation
later means reworking everything built on it (P0 first).

**Q: "Why does the owner's track start in month 1, when billing is only built in month 6?"**
A: Company registration, the D-U-N-S number, store accounts, the lawyer and the coach each
take weeks and can't be hurried. Started late, they would delay the launch long after the
code is finished (§3, §6).

**Q: "Why include the P1 tables in the first migration?"**
A: An empty table costs nothing. A schema that's complete from day one means no migrations
during P1, and the EXPLAIN tests can cover every named query early (M1).

## COMMON MISTAKES

- **Starting M6 (the coach) before M2 (authentication) and M3 (logging) are done.**
- **Treating the owner's track as "later"** (§3).
- **Faking a data gate** instead of deferring it (S5).
- **Merging large, multi-feature PRs** the owner can't review (S4).
- **Launching without the lawyer's and clinician's sign-off** (§7).
- **Letting the specs fall out of date** as decisions change during the build (§9).

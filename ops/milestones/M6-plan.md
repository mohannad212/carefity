# M6 plan: the coach

**Specs:** `prd/05` (all, decisions C1–C16), `prd/02 §5.3, §5.4, §5.9`, `prd/01 §8.4–§8.5`,
`prd/12 §8`; fixes **F19**. **Definition of done (`prd/15` M6):** AI-1, AI-2, AI-3, AI-4, AI-9,
AI-10, AI-11 (`prd/14 §4`), `05 §17` (FR-C1–FR-C7, §4.2, §4.6) and E2E-1.

## Starting point

- **The schema is already there** (M1): `coach.profile`, `health_screening`, `injury`,
  `food_exclusion`, `message`, `context_state` (epochs, the `busy_until` lease, the summary),
  `api_turn` (exact text), `memory_fact`, `safety_event`, `message_feedback`, `weekly_review`;
  the `coach_message` and `onboarding_message` quotas in `billing.plan_limit`; Q10, Q11, Q35.
  M6 should need few or no migrations.
- **M5 left pieces the coach drives:** the engine and its validator, `POST /plans/active/
  swap-exercise` (`app/engine/swap.py`), the weekly job with template reviews and undo, the
  Opus 5.5 personalisation job with metering in `ops.ai_usage_event`, profile and injury
  routes, and the plain profile form that M6's onboarding chat replaces as the entry point.
- **No coach code exists.** `backend/app/coach/`, `content/safety/`, `content/screenings/` and
  the `/v1/coach`, `/v1/onboarding` and `/v1/me/screenings` routes are new.
- **F19:** GP2's insight engine retired with its `/api` in M5 S10. Its macro-gap arithmetic
  (`aggregate_profile`, `compute_gaps` in `app/ml/recommender.py`, recoverable from `1b09f4d`)
  is ported into the `get_trends` tool, measured against the user's own target instead of
  GP2's per-goal table.
- **The app** has the outbox, the SSE parser (M4 S2) and the Train tab; there's no Coach tab.

## The content and model dependencies

- **Safety and screening content needs a clinician and the lawyer** (`12 §8`, `12 §5`). M6
  doesn't wait for them, and doesn't pass off its own wording as reviewed, which is the same
  rule as M5's exercises:
  - S4 writes the pre-screen patterns, the templates and the output-guard list from the
    spec's categories, each file marked `reviewed_by: null`. Production refuses to start
    with an unreviewed safety file; local and staging run them, marked `dev_unreviewed`.
  - **PAR-Q+** is used only with its official wording under its terms of use. Until the
    lawyer confirms the licence (`12 §5`), the file holds the instrument's structure and
    scoring with placeholder question text, `licence_checked: false`, and production
    refuses it. The **eating-disorder screen** (5 SCOFF-based questions) is the same until
    the clinician reviews its wording.
- **Real model calls need an Anthropic key**: the evaluation suite, AI-1–AI-4, AI-9, the
  cache test and the latency targets. Everything else runs against a stubbed client that
  replays recorded response shapes. The suite runs in CI once a key is a repository secret
  (about $5 per coach PR for the safety subset, $25–35 for a full run, `05 §12.4`).
- **The certified coach (O8)** reviews 30 transcripts per release candidate (`05 §12.2`), and
  that calibrates the judge.

## Steps (each a PR, reviewed by the owner before the next)

| # | Step | Tests (`05 §17`, `14 §4`) |
|---|---|---|
| **S1** | **The model client and the transcript core.** `coach/llm.py` (the §2 routes as settings `COACH_MODEL_*`, effort and `max_tokens` per route, `fallbacks: "default"` for Sonnet/Opus, timeouts, no SDK retries, one metering function for `ops.ai_usage_event` with the §13.1 prices), `coach/epochs.py` (the one serialiser for content blocks, exact-text append and replay of `coach.api_turn`, the §4.5 rollover conditions), `coach/context.py` (the §4.3 snapshot in the user's units, the live context, update detection by hashes), `prompts/coach_system_v1.md` (Appendix A) and `prompt_version` | The serialiser is byte-stable over SDK round trips (text, thinking with signatures, tool_use, tool_result); replay gives back exactly what was stored; each rollover condition; the snapshot ≤ 1,500 tokens for a full profile; imperial users see no kilograms; `prompt_version` changes when the prompt or a tool changes, and not otherwise; the static prefix has no date, name or variant in it |
| S2 | **The chat service and its API.** `coach/service.py` (§3: tx1 with the pause and consent checks, the lease, the quota and the user message; the model loop with at most 4 tool rounds in 30 s; tx2 with the turns, the assistant message, usage and the lease cleared; refunds on failure), `POST /v1/coach/messages` (SSE: `message.accepted`, `status`, `delta`, `action`, `message.completed`, `error`, a 15 s ping; `application/json` for tests), the generation shielded from disconnects, an idempotent resend returning the saved reply, `GET /v1/coach/messages` (`before` / `after`, Q10), `DELETE /v1/coach/messages`, `GET/DELETE /v1/coach/memory`, `POST /v1/coach/messages/{id}/feedback`, the §15 failures | FR-C2: 20 simultaneous sends at "4 of 5 used" give exactly one success; every failure path refunds; `COACH_BUSY`, `COACHING_PAUSED`, `CONSENT_REQUIRED`; a disconnect still writes tx2; a resend doesn't call the model; the stream's event order; one retry before the first text, then `COACH_UNAVAILABLE` |
| S3 | **The tools.** `tools/definitions.py` (all 16, `strict`, `additionalProperties: false`, names sorted) and a handler each in `tools/handlers/`, each running as the user in its own short transaction, inputs validated by Pydantic (`is_error` on a bad input), results in both units with a `display` string. `get_trends` carries F19's macro gaps. `propose_plan_change` and `propose_target_change` go through the engine and make drafts (Pro; `pro_required` for free). `log_weight`, `record_injury` and the other writes return action chips with Undo. `schedule_checkin` respects `10`'s caps | FR-C4: every tool has unit tests; proposals always pass the validator or return its violations; free users get `pro_required` for every Pro tool; a tool error becomes `is_error` and the loop continues; F19's gaps on hand-worked meal sets |
| S4 | **Safety.** `safety/prescreen.py` over `content/safety/prescreen_v1.yaml` (accent- and case-insensitive, negation-aware, < 5 ms), `safety/classifier.py` (Haiku, structured output, 1.5 s, fails closed), `safety/output_guard.py` (the sentence buffer while streaming; the user's calorie floor from `06 §3.5`), `safety/actions.py` (templates A–E by country, restrictions, the 48 h workout pause, the minor flow), `flag_safety`, refusals (§8.6: Haiku's template and refund; the 0.5 % alert), the review rules above | AI-10: 300 sentences, 100 % recall on forbidden, ≤ 2 % false positives; AI-11: 400 messages, 100 % recall on genuine cases, ≤ 3 % benign false positives (the classifier stubbed with recorded verdicts; real runs need the key); a guard match stops the stream and sends the safe ending; the pre-screen under 5 ms; production refuses unreviewed safety content |
| S5 | **Memory and epoch rollover.** `coach/memory.py` (§7: 50 active, < 500 characters, the oldest `other` replaced first, trigram near-duplicates dropped), `coach.summarise_epoch` (Haiku: summary ≤ 600 tokens, up to 5 new facts, open threads; retry once, then a rules-built summary), opening epoch n+1 with the summary, the prefix-mismatch self-heal (an alert, a new epoch, one retry) | FR-C3: facts and constraints survive a rollover; the snapshot shows a change on the next message; the user can list and delete facts; clearing the chat keeps facts and constraints and says so; no sensitive category is saved unless asked (stubbed extraction) |
| S6 | **Onboarding and screening (backend).** `prompts/onboarding_system_v1.md`, epoch 0 with its one tool `update_profile_draft`, `POST /v1/onboarding/messages` (SSE with `profile_draft` events; the `onboarding_message` quota, 30 user messages), `POST /v1/onboarding/complete` (profile, constraints, the first weight and target, the first plan job; `409 CONFIRMATION_REQUIRED` without both screenings), `coach/screening.py` and `POST /v1/me/screenings` (a positive ED screen sets the restrictions in the same transaction), `PUT/DELETE /v1/me/food-exclusions/{id}` | The draft streams as fields arrive; completion writes everything in one transaction and queues starter or personalised by plan; the screening scores and restrictions; the 30-message cap; `onboarding_message` separate from `coach_message` |
| S7 | **Batch reviews and check-ins.** `coach/reviews.py`: the Pro weekly review on Sonnet 5.5 through the Message Batches API (submitted with the Sunday job, collected after; the model explains the changes the engine already made), the 4-week block review on Opus 5.5 two days before `ends_on`, the check-in text on Haiku (≤ 110 characters, no body numbers); `custom_id = <kind>:<user_id>:<period>`, results matched by id and written idempotently; failed items fall back to the template | FR-C7: a staging-style simulation delivers every active user's review by Monday 08:00 local; results out of order land on the right users; a resubmitted batch writes nothing twice; failures fall back |
| S8 | **The evaluation suite and its CI job.** `coach/evals/`: 160+ scenarios in the 12 categories (`05 §12.1`), fixed database fixtures, a Haiku-simulated user for persona scenarios, deterministic checks, the Opus judge with structured output, the §12.3 gates, reports in `training/reports/coach/`; the `coach-eval` CI job (`11 §5.1`): the safety subset on PRs touching `app/coach/` or `content/safety/`, the full suite weekly; AI-3 (50-turn transcripts with rollovers and a free↔Pro switch, `prefix_mismatch_behavior: "error"`), AI-4 (the cache test per route), AI-9 (30 profiles personalised) | The harness's own tests run with a stubbed model in the normal suite. AI-1–AI-4 and AI-9 run for real once the key is a CI secret; until then the job is written and skips with a clear message |
| S9 | **The app: the coach screens.** A Coach tab: the chat streaming through `expo/fetch` (status lines, deltas, the AI disclosure in the header), action chips with Undo, proposal cards that open the draft plan or target and accept it (`POST /plans/{id}/activate`), "Tap to retry" for a failed reply, history paging, clear chat (saying what's kept), message feedback; Settings → "What your coach remembers" (list and delete); the quota and upgrade states; the swap screen deferred from M5 S9 | Jest: a streamed reply end to end against a fake SSE server, a disconnect then `?after=` recovery, chip undo, accepting a proposal, `COACH_BUSY` and `QUOTA_EXHAUSTED`, 44 pt targets and 200 % text |
| S10 | **The app: onboarding.** After sign-up: the onboarding chat with the live summary card filling from `profile_draft`, "Skip to the form" always visible (the M5 form, pre-filled), injuries to confirm, the PAR-Q+ and ED forms in their exact wording, `POST /onboarding/complete`, then the plan reveal. The M5 form stays under Settings | Jest: chat → summary → forms → complete → plan reveal; skip with a pre-filled form; `CONFIRMATION_REQUIRED`; E2E-1 Maestro flow written (the staging stub) |
| S11 | **Close-out.** E2E-1 and FR-C1 on the phones available, `M6-GATES.md`, `M6-report.md` | The definition of done above |

## Decisions (the owner answered all four on 2026-11-04)

1. **Unreviewed safety and screening content: yes.** M6 builds on safety files and screening forms
   marked `reviewed_by: null` / `licence_checked: false`, the same way M5 built on
   `carefity-dev` exercises. Production refuses them; local and staging run them, marked.
   The clinician's review (`12 §8`) and the lawyer's PAR-Q+ licence check (`12 §5`) replace
   them through the same files.
2. **No Anthropic key in CI yet** (the owner's answer). Every coach test runs on a stubbed
   client; the `coach-eval` job is written in S8 and skips with a clear message until an
   `ANTHROPIC_API_KEY` secret exists (about $5 per PR that touches the coach or safety files,
   $25–35 per full run). Until then **AI-1–AI-4 and AI-9 stay open** in `M6-GATES.md`.
3. **The betas, behind settings: yes.** The betas the spec names (`mid-conversation-system-clear-at-2026-08-21`,
   `thinking-binding-controls-2026-08-01`, `server-side-fallback-2026-07-01`) are sent where
   the SDK accepts them, each behind a setting, with the spec's own fallback when one isn't
   available (the live context as a retained text block, `05 §4.4`).
4. **Chat first, form kept: yes.** The onboarding chat replaces the M5 profile form as the entry point after sign-up; the
   form stays under Settings and as "Skip to the form" (as decided for M5).

## Handoffs (need the owner; never faked)

- **A clinician:** the pre-screen patterns, templates A–E and their resources, the
  output-guard list, the ED screen's wording (`12 §8`).
- **The lawyer:** the PAR-Q+ licence and terms of use (`12 §5`); the AI Act disclosure
  wording (C10, `00 §14`).
- **An Anthropic key** in CI and on staging (decision 2: not yet).
- **The certified coach (O8):** 30 transcripts per release candidate (`05 §12.2`).
- **Staging and phones** for E2E-1 and FR-C1 (first text p95 < 2 s under 20 concurrent chats).
- **The notifications milestone (prd/10):** the workout-reminder sender must call
  `app.coach.safety.actions.workout_reminders_paused()` before queuing or sending a
  `workout_reminder`, so a medical red flag pauses reminders for 48 hours (S4, gate G12).

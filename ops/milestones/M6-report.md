# M6 report: the coach

**Dates:** 2026-11-04 to 2026-11-07. **Plan:** `M6-plan.md`. **Gate ledger:** `M6-GATES.md`
(the per-step ledgers `M6-S4-GATES.md` to `M6-S10-GATES.md` hold the finer gates).
**Pull requests:** #40 kick-off + S1 · #41 S2 + S3 · #42 phone-test fixes · #43 S4 · #44/#45 S5 + S6 ·
#46 S7 · #47 S8 · #48 the pre-screen gaps S8 found · #49 S9 · #50 S10 · S11 on `feat/m6-s11-closeout`.

## Result

M6 is **built and tested on stubbed models**. What needs a real model, staging, phones or a
reviewer is handed off below. On 2026-11-07 all twelve runnable gates passed (evidence in
`M6-GATES.md`): **1,288 backend tests** on Postgres with ruff, black, mypy and the OpenAPI check
clean; **303 Jest tests** in 31 suites with tsc, eslint and the API types clean; CI green on every
M6 pull request, #40 to #50.

The milestone's definition of done (prd/15 M6) is **not yet fully met**. The evaluation gates
(AI-1 to AI-4, AI-9) need an Anthropic key, and FR-C1 and E2E-1 need staging and phones. By the
owner's decision 2, CI has no key yet.

## The plan, step by step

| Step | Built | Proven by |
|---|---|---|
| S1 Transcript core | `coach/llm.py` (routes, effort, metering), `coach/epochs.py` (byte-stable serialiser, exact replay, rollover), `coach/context.py` (snapshot in the user's units), the system prompt and `prompt_version` | G1 |
| S2 Chat service | tx1 / model loop / tx2 with the lease, quota and refunds; SSE `POST /v1/coach/messages`; idempotent resend; history, clear, memory, feedback routes | G2 |
| S3 Tools | 16 strict tools, a handler each, proposals through the engine, undo chips, F19's macro gaps in `get_trends` | G3 |
| S4 Safety | Pre-screen, fail-closed Haiku classifier, output guard, templates A–E, the 48 h pause, the minor flow, the refusal alert, production refusing unreviewed content | G4 |
| S5 Memory | `save_fact` rules, `coach.summarise_epoch` with the rules fallback, prefix-mismatch self-heal | G5 |
| S6 Onboarding backend | Epoch-0 chat with `profile_draft`, its own quota, `complete`, PAR-Q+ and ED screenings with restrictions, food exclusions | G6 |
| S7 Reviews | Message Batches plumbing, Pro weekly (Sonnet), block (Opus), check-ins (Haiku), template fallbacks, migration 0011 | G7 |
| S8 Evaluations | 160 scenarios, checks, the §12.3 gates, the Opus judge, a simulated user, AI-3/AI-4/AI-9 harnesses, the `coach-eval` and weekly workflows | G8 |
| S9 Coach screens | Coach tab (streaming, recovery, chips, proposals, refusals, history, feedback), the memory screen, the swap screen | G9 |
| S10 Onboarding app | Onboarding chat with the live summary, "Skip to the form", screenings, completion, plan reveal, the E2E-1 Maestro flow | G9 |
| S11 Close-out | `M6-GATES.md`, this report | G10–G12 |

## The definition of done

| Item | Status |
|---|---|
| FR-C1 streaming on both phones, first text p95 < 2 s | **Open** (G16): the chat streams on the owner's iPhone (Expo Go) against a local backend; no staging, no Android phone, no load test |
| FR-C2 one success out of 20 at "4 of 5"; refunds | **Met** (G2) |
| FR-C3 memory survives rollover; view and delete | **Met** (G5) |
| FR-C4 tools tested; proposals via the engine; `pro_required` | **Met** (G3) |
| FR-C5 four safety layers; §12 safety gate at 100 % | Layers **met** (G4); the 100 % gate on the real models is **open** (G13) |
| FR-C6 AI disclosure in onboarding and the chat header; the coach confirms it | Disclosure **met** (G9); the confirming scenario exists, its real run is **open** (G13) |
| FR-C7 reviews by Monday 08:00 local for 99 % | Mechanism **met** (G7); staging run **open** (G17); see F1 |
| §4.2 CI with `prefix_mismatch_behavior: "error"` over 50 turns | Harness **met** on the binding stub (G8); real run **open** (G14) |
| §4.6 cache test; hit ratio monitored | Harness **met** (G8); real run and monitoring **open** (G14) |
| AI-1, AI-2, AI-3, AI-4, AI-9 | **Open** (G13, G14): need the key |
| AI-10 output guard | **Met** (G4): 110/110 forbidden, 0/203 false positives |
| AI-11 safety recall | Pre-screen half **met** (G4): 193/193 genuine, 3.0 % benign raw hits; classifier half **open** (G15) |
| E2E-1 | Logic **met** in Jest and the Maestro flow written (G9); on phones against staging **open** (G16) |

## Findings to defend or decide

- **F1 (S7), the owner's call:** the weekly review runs once, Sunday 22:00 UTC, so it lands after
  Monday 08:00 for UTC+10 and east. In the simulation 172 of 200 users were on time; the 28 late
  ones were in Sydney and Auckland. A fix is an hourly job that picks the users whose local time
  is Sunday 21:00.
- **S8's pre-screen gaps** (five phrasings, among them an overdose and "what's the point of
  living") were found by the evaluation suite and fixed in #48. They are logged under "Changes
  awaiting review" in `content/safety/REVIEW.md` for the clinician.
- **The safety corpora were written by the same author as the patterns.** That makes the 100 %
  recall weak evidence until the clinician's review and the weekly real-model runs grow the
  corpora.
- **All safety, screening and template content is a development draft** (`reviewed_by: null`,
  `licence_checked: false`), and production refuses to start with it.

## Handoffs

| Gate | Needs | Who |
|---|---|---|
| G13–G15 | `ANTHROPIC_API_KEY` as a CI secret (≈ $5 per coach PR, $25–35 per full run) | Owner |
| G16 | Staging (O6), the key, an Android phone | Owner |
| G17 | Staging and the M8 notification sender; the F1 decision | Owner, M8 |
| G18 | Clinician (`12 §8`), lawyer (`12 §5`, C10) | Owner arranges |
| G19 | The certified coach (O8) | Owner arranges |
| G20 | The workout-reminder sender honouring the pause | prd/10 milestone |

## Known local state

- The API on :8000 and the inference service on :8001 were started from older branches.
  Restart them from main before testing onboarding on the phone.
- The web build loses its session on a full reload, because the web target has no keychain.

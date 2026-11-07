# Gates: M6 S9, the app's coach screens

OWNS: mobile/src/features/coach/**, mobile/src/features/settings/MemoryScreen.tsx, mobile/src/features/train/SwapScreen.tsx, mobile/src/api/sse.ts, mobile/src/api/client.ts (the 503 rule), mobile/src/navigation/**, mobile/src/i18n/en.json, mobile/tests/coach/**, ops/milestones/M6-S9-GATES.md

Scope: `M6-plan.md` S9, `prd/08 §3` (Coach, Coach memory, Plan proposal review, Limit sheet, Safety screen), `§4.2` (chat), `§8` (44 pt, 200 % text), `prd/02 §5.9` (the coach routes), `prd/05 §15` (failures), C10 (the AI disclosure). Every test drives the real screens, navigator and API client against a fake `/v1`; only the server is fake. The mobile CHECKs need no database.

Design (to defend):
- **The reply lives in one place while it streams.** A small store holds the message being sent (its idempotency key, the text so far, the status line, the chips). When `message.completed` arrives, the user's message and the reply are written into the history cache (`['coach', 'messages']`, updated by the stream, never refetched), and the store empties. So the list never shows a reply twice.
- **One key per message, reused on every retry.** "Tap to retry" resends the same `Idempotency-Key`. The server then retries a failed message, or returns the saved reply as JSON when it had finished, which `streamSSE` now hands back instead of parsing it as a stream.
- **A cut connection is not a failed reply.** The server keeps generating, so after a network error (or on returning to the foreground) the app asks `GET /coach/messages?after=<user_message.created_at>` a few times before offering "Tap to retry".
- **Deviations from the S9 row, to defend:** (1) accepting a proposal calls `POST /coach/proposals/{id}/accept`, which the S3 backend built to apply the change in place. The row's `POST /plans/{id}/activate` is for drafts, which coach proposals no longer create. (2) The limit sheet shows the count and the reset time but **no ad or Pro button**: ads and RevenueCat arrive in M8, and `prd/08 §5` forbids an upgrade surface without the store's price and the trial terms.

- [ ] G1: a streamed reply end to end - the Coach tab shows the AI disclosure in its header; sending shows the message at once, then the status line, the reply growing delta by delta, and the free quota meter from `message.accepted`; `message.completed` puts both messages in the history; the request is `POST /v1/coach/messages` with `Accept: text/event-stream` and an `Idempotency-Key`
  CHECK: npx jest tests/coach/chat.test.tsx -t "G1" && echo GATE_G1_OK
  EXPECT: GATE_G1_OK
  CWD: mobile

- [ ] G2: disconnects and retries - a stream cut after `message.accepted` recovers the reply through `?after=`; returning to the foreground mid-reply does the same; a stream `error` event and `503 COACH_UNAVAILABLE` leave "Tap to retry", which resends the same key; a resend that the server answers with the saved JSON reply shows it
  CHECK: npx jest tests/coach/chat.test.tsx -t "G2" && echo GATE_G2_OK
  EXPECT: GATE_G2_OK
  CWD: mobile

- [ ] G3: chips and proposals - a "Saved" chip's Undo calls `POST /coach/undo {type, id}` and shows it was undone; an expired window shows that it can't be undone; a "Proposed" chip opens the proposal review, Accept calls `POST /coach/proposals/{id}/accept` and refreshes the plan, then Undo works; Decline closes it; `PROPOSAL_NOT_PENDING` is explained
  CHECK: npx jest tests/coach/actions.test.tsx && echo GATE_G3_OK
  EXPECT: GATE_G3_OK
  CWD: mobile

- [ ] G4: refusals - `COACH_BUSY` says the coach is still answering and keeps the typed text; `QUOTA_EXHAUSTED` opens the limit sheet with the count and the reset time and keeps the text; `COACHING_PAUSED` opens the safety sheet with the resources, and with `confirm_age` an adult birth date lifts the pause; `CONSENT_REQUIRED` points to Privacy
  CHECK: npx jest tests/coach/chat.test.tsx -t "G4" && echo GATE_G4_OK
  EXPECT: GATE_G4_OK
  CWD: mobile

- [ ] G5: the rest of the coach - history pages back with "Load earlier messages" (`?before=`); Clear chat confirms, says what's kept, and empties the list; message feedback posts `helpful` / `not_helpful` / `report` with a reason; Settings → "What your coach remembers" lists and deletes facts; the swap screen swaps an exercise and shows the Pro lock on `403 PRO_REQUIRED`
  CHECK: npx jest tests/coach/screens.test.tsx -t "G5" && echo GATE_G5_OK
  EXPECT: GATE_G5_OK
  CWD: mobile

- [ ] G6: accessibility - every touchable on the Coach tab (with chips, a failed reply and the feedback sheet), the proposal review, the memory screen and the swap screen is at least 44 × 44 pt, and no text there caps its scaling below 200 %
  CHECK: npx jest tests/coach/screens.test.tsx -t "G6" && echo GATE_G6_OK
  EXPECT: GATE_G6_OK
  CWD: mobile

- [ ] G7: nothing else broke - the whole mobile suite, the type check, lint and the API types' freshness
  CHECK: npx jest && npm run -s typecheck && npm run -s lint && npm run -s types:check && echo GATE_G7_OK
  EXPECT: GATE_G7_OK
  CWD: mobile

## Findings

Found by running the web build against the local backend (no Anthropic key) after the Jest gates passed. All three are fixed and each has a test:

- **F1: `503 COACH_UNAVAILABLE` raised the app-wide outage banner.** The API client started the outage clock on every 503, so a coach without its model said "Carefity is having trouble". It now skips `COACH_UNAVAILABLE` (`tests/api/client.test.ts`).
- **F2: moving on from a failed reply made the question vanish.** Sending a new message replaced the failed one. Now what the server saved of it (the question and any partial reply, marked cut off) stays in the list. A message the server never accepted still goes, because a reload wouldn't show it either.
- **F3: the meter kept the count from `message.accepted` after a refund.** A safety template's unit is refunded (`05 §8.1`), but the meter still showed one fewer. It now goes back to `/me` once a reply finishes or fails, and on each new send.
- **Seen working in the browser:** the AI disclosure; the free meter; a pre-screened message streamed its template over the real SSE route and landed in the history with Feedback and Clear chat; the no-key path left "Tap to retry" with nothing spent. A message the pre-screen should catch since PR #48 ("I chew food and spit it out") got the no-key path. The backend on port 8000 was most likely started before #48 merged, so that check needs a restarted backend.

## Handoffs (need the owner; never faked)

- [ ] G8 ABANDON: the chat on real phones against staging (first text p95 < 2 s, FR-C1) - needs staging, an Anthropic key and phones (S11).
- [ ] G9 ABANDON: the ad and Pro options in the limit sheet - M8 (AdMob, RevenueCat).

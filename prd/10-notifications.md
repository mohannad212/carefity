# 10 — Notifications: Push, Email, Caps, Quiet Hours

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D8), `01 §10.3–§10.4b`, `05 §10`, `08 U12`.

---

## WHY THIS FILE EXISTS

The owner was explicit: free users should be notified "once every while", not five times a
day, and cheaply. Notifications are also the coach's way of speaking first, which is what
keeps fitness apps alive (`00 §3`). This file defines:
- every notification the product sends;
- who gets it, when, and how often;
- the rules that stop it from becoming noise;
- the privacy rule for the lock screen;
- the scheduling engine that enforces all of it on the server.

## WHAT PROBLEM IT SOLVES

- **Free users:** at most 3 useful nudges a week, from templates, so no AI cost.
- **Pro users:** a personalised daily check-in.
- **Everyone:** quiet hours, no health numbers on the lock screen, no reminder for
  something already done, and no duplicate sends even with several workers running.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| N1 | **Push is sent through the Expo Push Service** (the `exponent_server_sdk` Python package), using the device tokens in `identity.device`. | It's free, works on both platforms, and is native to the Expo app. |
| N2 | **Transactional email through Resend**, with SPF, DKIM and DMARC set up on the sending domain. **No marketing email in P1.** | Simple and deliverable. Less consent to manage. |
| N3 | **Caps (D8):** free ≤ **3 counted notifications per rolling 7 local days**. Pro ≤ **2 counted per local day**, of which ≤ **1** is an AI check-in. Transactional notifications don't count toward the caps but do respect quiet hours. | The owner's rule, enforced on the server. |
| N4 | **Quiet hours default to 21:00–08:00 local**, and the user can change them (`ops.notification_preference`). Nothing that counts is ever sent during quiet hours; it's moved to the end of the quiet period or dropped (§5). | Respect. |
| N5 | **Lock-screen privacy:** notification text never shows weight, body fat, calories, photos or health conditions. The "Show details in notifications" setting is **off** by default. | Others see lock screens (`12 §10`). |
| N6 | **Every notification category is opt-in through consent:** `push_coach`, `push_reminders`, `push_marketing` (`01 §3.7`). Granting the operating system's permission isn't the same as consenting to a category. | GDPR and store rules. Users control each kind separately. |
| N7 | **Free text comes from versioned templates** (`content/notifications/*.yaml`). **Pro check-in text is pre-written the night before through the Batch API** (Haiku 5.5, `05 §10`), then passes the output guard (`05 §8.4`). | $0 for free users, half price for Pro, safe. |
| N8 | **Suppression is checked when sending, not only when scheduling.** No "log your dinner" reminder if dinner is already logged. | Notifications stay accurate. |
| N9 | **Every send takes a per-user lock** and re-checks the caps in the same transaction (`01 §10.3`). | No double sends from parallel workers. |
| N10 | **No notifications for 72 hours after a crisis or eating-disorder safety event**, except transactional ones. | A safety rule (`05 §8`). |

---

## 2. The notifications

| Key | Category / consent | Plan | When | Counts toward cap | Deep link |
|---|---|---|---|---|---|
| `weekly_review_ready` | weekly_review / `push_reminders` | All | Monday 07:30 local, after the review is built (`05 §10`) | Yes | `carefity://review/{week}` |
| `workout_reminder` | workout_reminder / `push_reminders` | All | On planned session days at `workout_reminder_time`, if set (offered in onboarding) | Yes | `carefity://train/session/{id}` |
| `log_reminder` | log_reminder / `push_reminders` | All | At `log_reminder_time`, if set, **only** if fewer than 2 meals are logged today | Yes | `carefity://log` |
| `checkin_due` | coach_checkin / `push_reminders` | All | 28 days after the last check-in, at 09:00 local, then once more after 3 days | Yes | `carefity://progress/checkin/new` |
| `coach_checkin` | coach_checkin / `push_coach` | **Pro** | Daily at the preferred time (default 08:30) | Yes (the 1 AI per day) | `carefity://coach` |
| `winback` | system / `push_reminders` | Free | After 7, 14 and 30 days without opening the app, then never again until the user returns | Yes | `carefity://today` |
| `plan_ready` | system / (transactional) | Pro | When a personalised plan job finishes while the app is in the background | No | `carefity://train` |
| `trial_ending` | trial / (transactional) | Trial | Trial day 5, 10:00 local (`08 §5`) | No | `carefity://settings/subscription` |
| `billing_issue` | billing / (transactional) | Pro | When a `BILLING_ISSUE` event arrives (`09 §4.2`), at most once every 3 days | No | `carefity://settings/subscription` |
| `export_ready` | system / (transactional) | All | Data export finished (also emailed) | No | `carefity://settings/export` |

**Sent by the app itself, not the server:**
- **"Your lunch is ready to confirm"** when an offline photo has been recognised
  (`08 §4.1`);
- **the rest timer** (`08 §4.3`).

These never count toward the caps.

**What a typical free week looks like:**
1. the weekly review (Monday);
2. at most two of: a workout reminder, a log reminder or the check-in reminder;
3. ranked by the priority in §5.3.

---

## 3. Content rules

- **Title ≤ 40 characters, body ≤ 110,** written in plain, supportive English.
- **No shaming,** no "you failed", no guilt about food, no countdown pressure.
- **Default text (N5):**
  - "Your weekly review is ready"
  - "Leg day today: 45 minutes, you've got this"
  - "Time for your 4-week check-in photos"
- **With "Show details" on,** the text may include **non-body** numbers, for example
  "4 of 5 workouts done this week". **Body numbers never appear.**
- **Templates** (`content/notifications/templates_v1.yaml`) have a key, title, body and the
  variables allowed (`display_name`, `session_title`, `session_minutes`, `streak_days`,
  `week_label`). Missing variables fall back to a version of the template without them.
- **AI check-ins (Pro):**
  - the batch prompt (`prompts/checkin_v1.md`) receives today's planned session, the
    last 7 days' adherence and up to 3 memory facts;
  - it returns `{title ≤ 40, body ≤ 110}` as structured output;
  - **anything with digits next to a body word, or matching the output-guard patterns,
    is replaced by a template.**

---

## 4. The scheduling engine (`app/notifications/`)

### 4.1 Daily planner (a job every 15 minutes)

1. **Pick the users** whose local time is now between 00:15 and 00:29, their local
   "planning minute", using `identity.app_user.timezone`.
2. **Gather today's candidates** for each user from the table in §2: planned sessions,
   preferences, the check-in schedule, last app-open date, trial state, the review
   schedule.
3. **For each candidate, check:**
   - the consent for its category is granted (N6);
   - the user's plan tier allows it;
   - no safety pause is in effect (N10);
   - the user has a device with a push token.

   Then calculate the local send time.
4. **Quiet hours:**
   - if the send time falls inside quiet hours, move it to the end of the quiet period;
   - if that's more than 2 hours after the intended time, **drop it** for reminders that
     only make sense on time (`log_reminder`, `workout_reminder`).
5. **Rank by priority (§5.3) and apply the caps:**
   - **free:** the remaining weekly allowance, from sent counts over the last 7 local days
     plus anything already scheduled;
   - **Pro:** the remaining daily allowance.
6. **Insert `ops.notification` rows** with `status = 'scheduled'`, deduplicated by
   `(user_id, template_key, local_date)` through the job `dedupe_key` pattern.

### 4.2 Sender (a job every minute)

1. Take the due rows (Q26) with `FOR UPDATE SKIP LOCKED`, at most 500 per run.
2. For each row, in one transaction:
   - `pg_advisory_xact_lock(hashtextextended(user_id::text, 0))` (N9);
   - **check suppression again** (N8): for `log_reminder`, are 2 or more meals logged
     today? For `workout_reminder`, is the workout already done? For `checkin_due`, was a
     check-in completed? For `winback`, has the user opened the app since?
   - **check the caps again**, using the sent counts (Q27);
   - on any failure, `status = 'skipped'` with `skip_reason`.
3. **Send:** batches of up to 100 messages per Expo request. Each push carries:
   - `to`: the device's push token;
   - `title`, `body`;
   - `data: {url, notification_id, category}`;
   - `sound: 'default'`;
   - `channelId` (Android: `reminders`, `coach`, `account`).
4. **Record the result:** the push ticket ID goes into `provider_ticket`, with
   `status = 'sent'`. Errors become `failed` with the reason.

### 4.3 Receipt checker (every 15 minutes)

- Fetch the push receipts for tickets older than 15 minutes.
- **`DeviceNotRegistered`** → set `identity.device.push_token` to NULL.
- **`MessageRateExceeded`** → back off.
- Other errors are logged and counted, and **an alert fires if failures exceed 5%** of
  sends in an hour.

### 4.4 Time zones and daylight saving

- Every local time is converted with `zoneinfo`.
- **A time that doesn't exist** (clocks going forward) moves forward to the next valid
  minute.
- **A time that happens twice** (clocks going back) uses its first occurrence.
- **The planner runs per user's local day,** so a user who travels gets notifications in
  their new local time from the next day (`identity.app_user.timezone`).

---

## 5. Rules

### 5.1 Caps (N3), as code

```python
def counted_sent_last_7_local_days(user) -> int: ...      # Q27 over ops.notification
def can_send(user, n: Notification) -> bool:
    if n.transactional: return not in_quiet_hours(user, n.at)
    if safety_paused(user): return False                       # N10
    if user.tier == "free": return counted_sent_last_7_local_days(user) < 3
    today = counted_sent_today(user)
    return today < 2 and (not n.is_ai or ai_sent_today(user) < 1)
```

### 5.2 Pausing when users stop engaging

- **If the last 5 counted notifications** were all ignored (none opened, and no app open
  within 24 hours of each), counted notifications drop to **1 a week** until the user
  opens the app again.
- **After a `winback` sequence** (§2) with no return, counted notifications stop entirely.

### 5.3 Priority (when the cap forces a choice)

1. `weekly_review_ready`
2. `workout_reminder` (planned session today)
3. `checkin_due`
4. `coach_checkin`
5. `log_reminder`
6. `winback`

---

## 6. When a notification is opened (the app)

- **The app** navigates to `data.url` (the linking config in `08 §2`) and records the
  PostHog event `notification_opened {template_key, category}`.
- **The server** marks the notification as opened through `POST
  /me/notifications/{id}/opened`, which is idempotent and feeds §5.2. (It's a small
  addition to the API contract in `02 §5.2`.)

---

## 7. Email (N2)

| Email | When | Template |
|---|---|---|
| Verify email | Sign-up, and resend | `verify_email_v1` |
| Password reset | `/auth/password/forgot` | `password_reset_v1` |
| Data export ready | Export job finished | `export_ready_v1` |
| Account deletion confirmation | After the delete job | `account_deleted_v1` |
| New sign-in from a new device | First login on a device ID not seen before | `new_device_v1` |

- **Every email** comes from a `no-reply@` sending domain, with `Reply-To` set to support.
- **Plain-language text, no tracking pixels.**
- **The email bodies contain no health data.**

---

## 8. Permission prompt (`08` U12)

1. **When:** after the plan reveal (`08 §2`), a full-screen pre-prompt explains what the
   user will get, with toggles per category ("Workout reminders", "Weekly review",
   "Coach check-ins" for Pro).
2. **Then:** "Turn on" leads to the operating system's permission dialog. The toggles
   chosen are recorded as consent events (`source = 'prompt'`).
3. **If permission is denied,** a gentle reminder may appear **once**, 14 days later, in
   Settings, with a link to the system settings. It's never shown as a pop-up again.

---

## 9. Measurement and tuning

- **Per template:** sends, opens (open rate), app opens within 1 hour, opt-outs from that
  category within 24 hours, and the 7-day retention of people who received it against
  those who didn't. Dashboards are in `13`.
- **A switch per template** in `/meta/config` (`features.notifications.<key>`) turns it off
  immediately without a release.
- **Any template with a 24-hour opt-out rate above 2%** is reviewed and rewritten.

---

## 10. Code layout

```
backend/app/notifications/
  catalogue.py      # §2 definitions (key, category, consent, counted, priority, deep link)
  planner.py        # §4.1
  sender.py         # §4.2 (Expo client, batching)
  receipts.py       # §4.3
  rules.py          # caps, quiet hours, suppression, safety pause, engagement backoff
  email.py          # Resend client + templates
backend/content/notifications/templates_v1.yaml · email/*.html
```

---

## 11. Tests

- **Cap properties:** over 10,000 simulated days with random candidates:
  - free never exceeds 3 per rolling 7 local days;
  - Pro never exceeds 2 counted per day, or 1 AI per day;
  - nothing that counts is sent in quiet hours.
- **Daylight saving:** planning across the March and November changes in
  `America/New_York` and `Europe/London`.
- **Suppression:** a meal logged at 19:59 cancels a `log_reminder` scheduled for 20:00
  (the sender re-checks).
- **Concurrency:** two sender workers processing the same user → one send (N9).
- **Receipts:** `DeviceNotRegistered` clears the token. Never sending to a token that's
  been cleared.
- **Content:** every template renders with and without its optional variables, and AI
  check-ins with body numbers are replaced by a template.

---

## 12. Acceptance criteria

| FR | Accepted when |
|---|---|
| FR-M1 | Push works on both platforms in preview builds. Each category's consent is respected. Quiet hours hold. |
| FR-M2 | The §11 cap properties pass. A free test user over 30 simulated days receives at most 3 counted per week. |
| FR-M3 | Pro check-ins are generated through the batch, pass the guard, and arrive at the preferred time ±5 minutes for 99% of users in a staging run |

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why at most 3 a week for free users? More notifications bring people back."**
A: Up to a point, and then they get turned off for good, or the app gets deleted. Three
useful, well-timed nudges a week keep the channel alive at no AI cost. Pro's daily check-in
is part of what people pay for (N3).

**Q: "Why check suppression when sending, and not only when scheduling?"**
A: The plan for the day is made at midnight. By 20:00 the user may already have logged
dinner. Checking at send time is what makes reminders accurate rather than annoying (N8).

**Q: "Why no weight numbers in notifications?"**
A: Lock screens are seen by other people. A body number on someone's lock screen is a
privacy harm we'd be causing. Off by default, and even with details on, body numbers are
never shown (N5).

## COMMON MISTAKES

- **Treating the operating system's permission as consent** to every category (N6).
- **Scheduling in UTC,** or forgetting daylight saving (§4.4).
- **Sending without re-checking caps under a lock** (N9).
- **Putting health values in the notification text** (N5).
- **Generating Pro check-ins one at a time at send time** instead of through the nightly
  batch (N7).
- **Continuing to remind someone who has stopped engaging** (§5.2).

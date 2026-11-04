# 06 — Plan Engine: Energy, Macros, Templates, Validation, Progression

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D15, F15, §5), `01 §4, §5.6, §7`, `05 §6` (the tools that call
this engine).

---

## WHY THIS FILE EXISTS

D15 says the language model never produces a personalised number. Something else has to,
and it must be correct, safe, explainable and testable: that's this engine. It turns a
profile, a body and a training history into calorie targets, macro targets, a training
plan, session-by-session progression, and weekly adjustments.

It's deliberately **plain, deterministic Python**: the same inputs always give the same
plan. Every rule has a reason and a test.

## WHAT PROBLEM IT SOLVES

- **GP2 had one static formula** (Mifflin-St Jeor × activity, `06-recommendation-engine.md`
  §2) and no training at all (F15).
- **Users need targets that respect their real body**, which means lean mass from InBody
  when we have it.
- **Plans need to respect their equipment, schedule, experience and injuries.**
- **Targets and plans need to adapt** to what actually happens, never crossing a safety
  floor.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| E1 | **The engine owns every personalised number.** The coach calls it and explains the results (D15, `05` C2). | Testable and safe. |
| E2 | **The engine core is pure functions** (`engine/core/*`): no database, no clock, no network. The current date and all data are passed in as arguments. | Deterministic, and property-testable (§14). |
| E3 | **Templates are written by a certified coach, version-controlled, and need `reviewed_by` before they can be published** (`00 §17` Q6). | Safety, and it allows an honest "designed with a certified coach" claim. |
| E4 | **Templates are slot-based** (movement patterns with set and rep ranges). The engine fills each slot with an exercise that fits the user's equipment, injuries and level. | One template serves many users safely. |
| E5 | **Pro personalisation is a bounded choice.** The engine lists the allowed options, Opus 5.5 chooses among them and explains why, and the validator checks every choice (§6). | The model adds judgement without ever going outside safe limits. |
| E6 | **Every plan and every target passes the validator before it's saved** (§7). After a failure: up to 2 retries with feedback, then the deterministic result. | No unchecked output reaches users. |
| E7 | **Energy:** Katch-McArdle when a confirmed InBody result from the last 90 days gives lean mass, otherwise Mifflin-St Jeor (F15). | Uses the user's real body when we have it. |
| E8 | **Adaptive targets for Pro** (from the weight trend and logged intake), with data-sufficiency rules and a limit on how fast they change (§3.6). | Adapts to reality without jumping around. |
| E9 | **Fixed safety floors and maximum rates** (§3.5). They're never relaxed by the model, the user or a template. | Safety (`00 §14`). |
| E10 | **Every output records `engine_version`, and its inputs are stored** (`plan.snapshot`, `target.inputs`). | "Why is my target X?" can always be answered, and any result can be reproduced. |
| E11 | **Everything is metric inside the engine.** Display conversion happens elsewhere (`08`). | One source of truth. |

---

## 2. Inputs (`engine/core/types.py`)

```python
@dataclass(frozen=True)
class EngineInput:
    today: date                          # user's local date (01 §2.4)
    sex: Literal["female","male"] | None
    age_years: int                       # from birth_date
    height_cm: float
    weight_kg: float                     # trend weight if ≥ 3 weigh-ins in 14 days, else latest entry
    lean_mass_kg: float | None           # confirmed InBody ≤ 90 days old (E7)
    percent_body_fat: float | None
    activity_level: Literal["sedentary","light","moderate","active","very_active"]
    goal: Literal["lose_fat","build_muscle","recomp","get_fit","maintain"]
    target_weight_kg: float | None
    target_date: date | None
    experience: Literal["none","beginner","intermediate","advanced"]
    training_days_per_week: int
    training_weekdays: tuple[int, ...] | None   # 1=Mon … 7=Sun (coach.profile.training_weekdays, 01 §4.1)
    session_minutes: int
    location: Literal["gym","home","both"]
    equipment: frozenset[str]
    injuries: tuple[Injury, ...]          # active only
    restrictions: frozenset[str]          # from screening / safety (01 §4.2)
    history: TrainingHistory              # exercise_progress rows + last 4 weeks of workouts
    intake: IntakeHistory | None          # daily summaries, last 28 days (adaptive only)
```

---

## 3. Energy and macros (`engine/core/energy.py`, `macros.py`)

### 3.1 Resting energy (BMR)

**Katch-McArdle** (when `lean_mass_kg` is known): `BMR = 370 + 21.6 × LBM_kg`.
This is the same formula InBody uses for the BMR it prints, which `07 §2.3` uses to
cross-check extractions.

**Mifflin-St Jeor** otherwise:
`BMR = 10·W + 6.25·H − 5·A + s`, where `s = +5` (male), `−161` (female), or `−78` (sex not
stated, the midpoint, documented as an approximation).

**Worked example:** a 30-year-old man, 178 cm, 82 kg → `820 + 1112.5 − 150 + 5` = **1,787.5
kcal**. With an InBody lean mass of 66 kg → `370 + 1425.6` = **1,795.6 kcal**.

### 3.2 Daily expenditure (TDEE)

`TDEE = BMR × PAL`:

| `activity_level` (as described in the app) | PAL |
|---|---|
| Sedentary: desk job, little exercise | 1.20 |
| Light: exercise 1–3 days a week | 1.375 |
| Moderate: exercise 3–5 days a week | 1.55 |
| Active: hard exercise 6–7 days a week | 1.725 |
| Very active: physical job **and** training | 1.90 |

**Consistency rule:** if the chosen level is lower than the training days imply (for
example "sedentary" with 4 or more planned days), use the level those days imply, and
tell the user in the target's explanation.

### 3.3 Adjusting for the goal

| Goal | Daily target |
|---|---|
| `lose_fat` | `TDEE − deficit`, where `deficit = r × weight_kg × 7700 / 7`. `r` = 0.5% of body weight per week by default; 0.75% if BMI ≥ 30 or body fat ≥ 30% (male) / 38% (female); never more than 1.0% (§3.5). The deficit is also capped at 25% of TDEE. |
| `build_muscle` | `TDEE × (1 + m)`. `m` = 10% for beginners (cap +350 kcal), 7% intermediate (cap +250), 5% advanced (cap +200). |
| `recomp` | `TDEE × 0.95`. Recommended only for beginners, people returning to training, or body fat ≥ 25% (male) / 32% (female). Otherwise the engine suggests `lose_fat` or `build_muscle` and explains why. |
| `get_fit`, `maintain` | `TDEE` |

- **7,700 kcal per kg** is the conventional energy of fat-dominant weight loss. It's an
  approximation, and the adaptive estimate (§3.6) corrects it with real data.
- **Is the deadline realistic?**
  `required_r = (weight − target_weight) / weeks_to_target_date / weight`.
  - If `required_r` exceeds the allowed `r`, the plan uses the allowed rate.
  - The engine returns the realistic date as `realistic_target_date`, and the coach
    explains the difference. **The deadline never pushes the rate above the limit.**

### 3.4 Macros

- **Protein:** `round5(f × ref_weight)`.
  - `f` = 2.0 g/kg for `lose_fat` and `recomp`, 1.8 for `build_muscle`, 1.6 for `get_fit`
    and `maintain`.
  - `ref_weight` = the body weight if BMI < 27, otherwise the weight at BMI 27 for the
    user's height. That avoids excessive protein targets at higher body weights.
  - Bounds: at least 1.2 g/kg of `ref_weight`, at most 2.5 g/kg of body weight. These
    values sit inside the range in the published evidence (the ISSN position stand gives
    1.4–2.0 g/kg/day for most people who exercise).
- **Fat:** `round5(max(0.6 × weight_kg, 0.20 × kcal / 9))`, capped at `0.35 × kcal / 9`.
- **Carbohydrates:** `round5((kcal − 4·protein − 9·fat) / 4)`, at least 50 g.
  - If the remainder falls below 50 g (only possible near the floors), reduce fat toward
    its minimum first, then protein toward 1.6 g/kg.
  - If carbohydrates still come out below 50 g, **raise kcal** to reach it and record
    `floor_adjusted: true`.
- **Fibre (shown, not a target):** 14 g per 1,000 kcal.
- **Results are rounded to 5 g and to 10 kcal**, and the stored `inputs` record the
  unrounded values.

### 3.5 Safety floors and limits (hard; E9)

| Rule | Value |
|---|---|
| Minimum kcal | `max(1500 male / 1200 female / 1350 sex not stated, round(BMR))` |
| Maximum deficit | 25% of TDEE |
| Maximum loss rate | 1.0% of body weight per week |
| Maximum surplus | the caps in §3.3 |
| **Weight-loss goals not allowed** if any of these | BMI < 18.5; a target weight below BMI 20; the restriction `no_weight_loss_targets` or `pregnancy_mode`. In these cases the goal becomes `maintain` and the coach explains why (`05 §8`). |
| `pregnancy_mode` | No deficit, no new training plans. The existing plan is shown, with the advice to "confirm with your healthcare provider". |
| Change in kcal target between versions | At most ±150 kcal per week (adaptive), or a new baseline after a goal change. That stops jumps. |

The database `CHECK` constraints (`01 §5.6`) are a last line of defence only. These rules
are enforced and tested here.

### 3.6 Adaptive expenditure estimate (Pro only, weekly; `engine/core/adaptive.py`)

**Trend weight (daily):**
- an exponentially weighted moving average with α = 0.10 per day;
- on a day with a weigh-in after a gap of `g` days, the weight given to it is
  `α_eff = 1 − (1 − α)^g`;
- the trend isn't updated on days without a weigh-in.

**Enough data** (in the last 21 days, all of them):
- at least **14 "complete" intake days**: days with 2 or more meals logged, or with
  logged kcal ≥ 60% of the target;
- at least **8 weigh-ins spanning 14 days or more**.

**Estimate:**
- the slope `s` (kg/day) of the trend weight over the window, by linear regression;
- `TDEE_obs = mean(kcal on complete days) − s × 7700`;
- `conf = min(1, complete_days / 21) × min(1, weigh_ins / 12)`;
- `TDEE_est = conf × TDEE_obs + (1 − conf) × TDEE_prev`, where `TDEE_prev` is the last
  estimate, or the formula TDEE the first time.

**Plausibility check:**
- `TDEE_est` must fall within `[0.75, 1.35] × TDEE_formula`.
- If it doesn't, keep `TDEE_prev`, record `flag: check_logging`, and the weekly review
  gently asks about missed logs.

**Result:**
- **The new target** is the goal adjustment (§3.3) applied to `TDEE_est`, limited by
  §3.5 (including ±150 kcal a week).
- **Stored in `body.trend_daily`** (`tdee_estimate_kcal`, `tdee_confidence`), and a new
  `nutrition.target` row when the target changes, with `method = 'adaptive'` and the
  full inputs.
- **Logging under-reporting doesn't break it.** If a user consistently under-logs, the
  estimate becomes an *effective* expenditure for their way of logging, so the targets
  stay consistent with how they actually track. That's a known strength of this approach.

---

## 4. Training templates

### 4.1 Format

- **The source files:** `content/templates/<slug>.yaml`, validated against
  `content/templates/schema.json`.
- **Published** into `training.program_template.body` (`01 §7.2`) by
  `scripts/publish_templates.py`.

```yaml
slug: fullbody_beginner_3d_gym
version: 1
goal: [lose_fat, build_muscle, recomp, get_fit, maintain]
level: beginner                       # none|beginner → beginner templates
days_per_week: 3
location: gym                         # gym | home | both
weeks: 4
author: "<coach name>"
reviewed_by: "<coach name, certification>"     # required to publish (E3)
deload_week: null                     # beginners: none in a 4-week block; autoregulated (§10)
session_minutes: [45, 60]
days:
  - name: "Full body A"
    slots:
      - pattern: squat              # §4.2
        preferred: [goblet_squat, back_squat, leg_press]
        sets: [3, 3]                 # [min, max] the engine/LLM may choose within
        reps: [8, 12]
        rir_by_week: [3, 2, 2, 1]
        rest_s: 120
      - pattern: horizontal_push
        preferred: [dumbbell_bench_press, machine_chest_press, push_up]
        sets: [3, 3]
        reps: [8, 12]
        rir_by_week: [3, 2, 2, 1]
        rest_s: 90
      # …hinge, horizontal_pull, vertical_push, core
  - name: "Full body B"
    slots: […]
weekly_volume_targets:               # sets per primary muscle per week: [min, max] (validator V7)
  quads: [6, 12]
  chest: [6, 12]
  back: [8, 14]
progression: double_progression      # §9
```

### 4.2 Movement patterns

`squat`, `hinge`, `lunge`, `horizontal_push`, `vertical_push`, `horizontal_pull`,
`vertical_pull`, `core_anti_extension`, `core_rotation`, `carry`, `calf`,
`isolation:<muscle>` (biceps, triceps, lateral_delts, hamstrings, glutes, …), and
`conditioning` (bike, rower, walk; for `get_fit` and `lose_fat`).

### 4.3 The template set for launch (the coach writes and reviews them, `15` M5)

| # | Template | Level | Days | Location |
|---|---|---|---|---|
| 1 | Full-body A/B | beginner | 2 | gym |
| 2 | Full-body A/B | beginner | 3 | gym |
| 3 | Full-body A/B (dumbbells + bodyweight) | beginner | 3 | home |
| 4 | Full-body bodyweight only | beginner | 3 | home (no equipment) |
| 5 | Upper/lower | beginner–intermediate | 4 | gym |
| 6 | Upper/lower (dumbbells) | beginner–intermediate | 4 | home |
| 7 | Full-body ×3 + conditioning | intermediate | 4 | gym |
| 8 | Push/pull/legs | intermediate | 3 | gym |
| 9 | Push/pull/legs ×2 | advanced | 6 | gym |
| 10 | Upper/lower + arms | intermediate–advanced | 5 | gym |
| 11 | Strength-focused full body | intermediate | 3 | gym |
| 12 | Return to training / low impact | none–beginner | 2–3 | both |

**Templates 1–4 and 12 are the free starter plans** (`00 §5`). Every template is available
to Pro personalisation.

### 4.4 Authoring workflow

1. The coach writes or edits the YAML in the repository (a pull request).
2. **CI checks:**
   - schema validation;
   - **simulation tests** (§14.3): for every combination of equipment and injuries in
     the test matrix, every slot can be filled, and the weekly volume stays within
     `weekly_volume_targets`;
   - session time estimate within `session_minutes`.
3. The coach sets `reviewed_by`.
4. `publish_templates.py` inserts a new `(slug, version)` row with `status =
   'published'`. Existing plans keep pointing at their own version (`01 §7.2`).

---

## 5. The free starter plan (deterministic; `engine/core/plan_builder.py`)

1. **Choose the template:**
   - filter on `goal ∈ template.goal`, matching level (`none` counts as `beginner`),
     `days_per_week`, and `location` (`both` accepts either);
   - if nothing matches exactly, the nearest number of days (lower first);
   - ties are broken by the template's catalogue order.
2. **Assign days:** use `training_weekdays` if given. Otherwise the defaults: 2 days → Mon
   and Thu; 3 → Mon/Wed/Fri; 4 → Mon/Tue/Thu/Fri; 5 → Mon–Fri except Wed plus Sat; 6 →
   Mon–Sat. Then set `plan_session.scheduled_on` for each week starting on `starts_on`
   (the next Monday, or tomorrow if it's a Sunday).
3. **Fill each slot** (`engine/core/selection.py`):
   - **candidates:** active exercises with `pattern` matching, `equipment ⊆
     user.equipment`, a level within the user's level + 1, and
     `contraindicated_regions ∩ regions of active injuries with severity ≥ moderate =
     ∅`;
   - **mild injuries:** candidates that load the region are allowed but ranked last, with
     a note;
   - **ranking:**
     1. the template's `preferred` order;
     2. exercises the user already knows (in `exercise_progress`);
     3. not already used in another slot of the same session;
     4. a hash of `(user_id, slot_key)`, so ties break the same way every time but
        differently between users;
   - **no candidate at all:** fall back to the pattern's bodyweight default
     (`content/exercises/fallbacks.yaml`). If even that's excluded, drop the slot and add
     a validator **warning** (the coach explains).
4. **Sets and reps:** the lower end of each range for beginners, the middle for others.
   RIR from `rir_by_week`.
5. **Loads (`load_kg_suggested`):** from the user's history (§9.2) when they know the
   exercise. Otherwise `null`, and the app shows "Pick a weight you could lift for
   {rep_max + rir} reps". **We never invent a starting load.**
6. **Validate** (§7) → `training.plan` (`kind = 'starter'`, `generated_by = 'engine'`).

---

## 6. The personalised plan (Pro; `engine/personalise.py`, run in a worker)

1. **The engine builds the option space** (deterministic):
   - up to **3 eligible templates**;
   - for each slot, up to **5 eligible exercises** (step 3 of §5, ranked);
   - the allowed set and rep ranges for each slot;
   - allowed changes to weekdays;
   - warnings.
2. **The prompt to Opus 5.5** (`effort: "high"`, structured output, `05 §2`):
   - the option space;
   - the snapshot-style profile (`05 §4.3`);
   - preferences from memory ("dislikes running");
   - a summary of the last 4 weeks of training;
   - the instruction to choose only from the options and to explain each choice in the
     user's words.
3. **Output schema:**

```python
class PersonalisedChoice(BaseModel):
    template_slug: str
    weekdays: list[int]                          # subset rules checked by validator
    slots: list[SlotChoice]                      # one per (day, slot): exercise_slug, sets, rep_min, rep_max
    rationale: str = Field(max_length=1200)      # shown to the user
    notes_for_coach: list[str] = Field(max_length=5)   # stored for future chats ("prefers machines for back")
```

4. **Validation:**
   - every choice must be inside the option space;
   - then the full validator (§7) runs;
   - **if anything fails,** one retry with the list of violations appended as a
     mid-conversation `system` message;
   - **if it fails again,** use the deterministic plan from §5 plus a validator note, and
     report the failure to the evaluation monitoring.
5. **Saved as:** `training.plan` with `kind = 'personalised'` and `generated_by =
   'engine+claude-opus-5-5'`. `snapshot` holds the option space, the choice and the
   validator report.
6. **Cost:** about 15–25k input and 4–8k output tokens, so **$0.20–0.40 per plan**
   (`05 §13`).

**Changes proposed in chat** (`propose_plan_change`, `05 §6`) use the same path, limited to
the requested change: the engine builds the option space for that one change, and the
validator checks the whole resulting plan.

---

## 7. The validator (`engine/core/validator.py`)

A **hard** failure blocks the plan. A **soft** one is saved as a warning the coach can
explain.

| # | Rule | Severity |
|---|---|---|
| V1 | The calorie target respects §3.5 (floor, maximum deficit, maximum rate) | Hard |
| V2 | The macros respect the bounds in §3.4, and `4p + 4c + 9f` is within ±2% of kcal | Hard |
| V3 | No exercise uses equipment the user doesn't have | Hard |
| V4 | No exercise is contraindicated for an active injury of moderate or greater severity | Hard |
| V5 | Exercises that load a mildly injured region appear at most once per session, and with a note | Soft |
| V6 | Every exercise is at or below the user's level + 1 | Hard |
| V7 | Weekly sets per primary muscle are within the template's `weekly_volume_targets`; secondary muscles count as 0.5 | Hard |
| V8 | Each muscle trained on at most 3 days a week, and never on consecutive days with ≥ 6 sets each (beginners) | Hard |
| V9 | Estimated session time within `session_minutes` ± 10 min: (sets × (work 40 s + rest)) + warm-up 8 min | Soft |
| V10 | Sessions only on the user's weekdays when they're given | Hard |
| V11 | Sets, reps and RIR inside the template's ranges | Hard |
| V12 | No more than 12 working sets of a single exercise per week | Hard |
| V13 | `pregnancy_mode` → no new plans | Hard |
| V14 | `no_weight_loss_targets` → goal and target not in a deficit | Hard |
| V15 | Every scheduled session is on or after `starts_on`, with no two on the same date | Hard |
| V16 | A personalised choice is inside the option space (§6) | Hard |
| V17 | No movement pattern missing for a whole week that the template marks `required` | Soft |
| V18 | A change from the previous plan version: kcal within ±150 (adaptive) and sets per muscle within ±20%, unless the goal changed | Hard |

The validator returns `{ok, violations: [{rule, severity, message, path}]}`. Messages are
written so that the coach (`05`) and `422 PLAN_VALIDATION_FAILED` (`02 §3`) can show them
directly.

---

## 8. Weekly metrics and adjustments (`engine/core/weekly.py`, run Sunday night)

**Metrics (every user)**, computed from the last 7 local days:
- `sessions_done / sessions_planned`;
- complete intake days;
- average intake against the target;
- trend weight change and slope;
- for each main lift (the first two slots of each session), the change in estimated 1RM
  over 3 weeks;
- RIR shortfall (target RIR − logged RIR, averaged);
- average perceived effort.

**Adjustment rules (Pro only; free users get the metrics and the template review).**
They're applied in this order, and the result passes the validator:

| Signal (over the last 2 weeks unless stated) | Change |
|---|---|
| Losing more than 1.25 × the target rate, with ≥ 70% logging adherence | +100–150 kcal |
| Losing less than 0.5 × the target rate (or gaining while on `lose_fat`), with ≥ 80% logging adherence and adaptive confidence ≥ 0.5 | −100–150 kcal, within the floors |
| `build_muscle` with weight gain above 0.5%/week | −100 kcal |
| `build_muscle` with no gain over 3 weeks and ≥ 80% adherence | +100–150 kcal |
| Session adherence < 60% | Suggest reducing days (the coach asks; it's not applied automatically) |
| RIR shortfall ≥ 1.5 **and** perceived effort ≥ 9, for 2 weeks | Bring the deload forward to next week |
| A main lift with no estimated-1RM progress for 3 weeks, adherence ≥ 80% | Suggest a swap for that slot (a proposal, `05 §6`) |
| Everything on track | No change. The review celebrates it. |

**Applying it:** the engine writes the new `nutrition.target` and/or the plan version.
The review (`05 §10`) explains it, and it can be undone within 7 days (`02 §5.10`).
**Changes to calories under 50 kcal aren't made**, because they'd be noise.

---

## 9. Session-to-session progression (`engine/core/progression.py`)

### 9.1 Double progression (the default)

For each exercise slot with a rep range `[r_min, r_max]` and a target RIR:
1. **Increase the load** when **every working set** last session reached `r_max` at or
   below the target RIR. Increments:

   | Equipment | Increase |
   |---|---|
   | Barbell, lower body | +5 kg (+10 lb) |
   | Barbell, upper body | +2.5 kg (+5 lb) |
   | Dumbbells | next pair (+2 kg / +5 lb per dumbbell) |
   | Machines | the next stack step (+5 kg default) |
   | Bodyweight | progress reps to `r_max + 4`, then suggest the `progression_next` exercise from the catalogue |

2. **Keep the load and aim for +1 rep** on the sets below `r_max`, while within range.
3. **Reduce the load by 5–10%** when, for **2 sessions in a row**, the first set ended
   below `r_min` or the RIR was 0 before `r_min`.

### 9.2 Suggested loads and estimated 1RM

- **Estimated one-rep max (Epley, with RIR):** `e1RM = load × (1 + (reps + rir) / 30)`,
  only for `reps + rir ≤ 12`. Otherwise it's left out.
- **Suggesting a load for a known exercise:** take the latest top set, and apply §9.1.
- **A related exercise** (same pattern and equipment class) may seed a suggestion at 80%
  of the equivalent load, shown as "starting suggestion: adjust by feel".
- **The workout screen shows:** "Last time 60 kg × 10, 10, 9 → today 60 kg, aim for 10,
  10, 10".

---

## 10. Deloads and blocks

- **Blocks are 4 weeks** (`plan.ends_on = starts_on + 28 days − 1`).
- **Deload week** (intermediate and advanced templates, week 4): sets −40% (rounded,
  minimum 1 per exercise), the same loads, RIR +2.
- **Beginners:** no scheduled deload in a block, but one is **brought forward**
  automatically by the fatigue rule in §8.
- **At the end of a block:**
  - **Free:** the starter plan repeats with progression carried over. Every second block
    the template rotates (A/B variants), deterministically.
  - **Pro:** the 4-week block review (`05 §10`) builds the next block from §6 with an
    updated option space (stalled lifts swapped, volume adjusted from the metrics in
    §8).

---

## 11. The exercise catalogue (`content/exercises/*.yaml` → `training.exercise`)

- **Launch catalogue: about 150 exercises** covering every pattern in §4.2 for every
  equipment level: none, bands, dumbbells, kettlebell, bench, pull-up bar, barbell,
  machines and cables.
- **Each entry:** `slug`, `name`, `pattern`, `primary_muscle`, `secondary_muscles`,
  `equipment`, `mechanic`, `level`, `contraindicated_regions`, `is_bodyweight`,
  `progression_next` and `regression_prev` (slugs), `instructions` (3–6 steps, written by
  us), `media_key`, `source`, `licence`.
- **`contraindicated_regions`** is chosen by the coach per exercise, using the injury
  regions in `01 §4.3` (for example `back_squat`: knee, lower_back, hip).
- **Media:** simple illustrations or short loops that we commission or license
  (`licence` recorded). **Never copied from other apps or sites.**
- **Open exercise databases** (free-exercise-db, wger) can be a *reference* while writing.
  Text or media is copied from them only if their licence allows it, and that licence is
  recorded.

---

## 12. Plan lifecycle

```
draft ──activate──► active ──supersede──► superseded ──(within 7 days) activate──► active
  │                   │
  └─(expires 7 days)  ├──block end──► completed
                      └──user stops──► abandoned
```

- **Drafts expire 7 days after they're created** (a cleanup job). `ux_plan__one_active`
  guarantees there's at most one active plan (`01 §7.3`).
- **Activating a plan**, in one transaction:
  1. supersede the current plan;
  2. activate the new one;
  3. insert the new `nutrition.target` with `plan_id`;
  4. schedule its `plan_session.scheduled_on` dates from the activation date.

---

## 13. Code layout

```
backend/app/engine/
  core/types.py · energy.py · macros.py · adaptive.py · selection.py · plan_builder.py
  core/validator.py · progression.py · weekly.py · deload.py      # pure functions only (E2)
  service.py        # loads EngineInput from DB, calls core, persists plan/target (one tx)
  personalise.py    # §6 option space + Opus call + retry/fallback (worker)
backend/content/templates/*.yaml · schema.json
backend/content/exercises/*.yaml · fallbacks.yaml
backend/scripts/publish_templates.py · seed_exercises.py
```

---

## 14. Tests

1. **Worked formula examples** (golden): BMR, TDEE, every goal adjustment and the macros
   for 12 fixed people (male, female, sex not stated; BMI 18–40; with and without lean
   mass), with expected values computed by hand in the test file.
2. **Property tests** (Hypothesis) over random `EngineInput`:
   - **targets:** kcal ≥ floor; deficit ≤ 25%; rate ≤ 1%/week; macros consistent (V2);
     no deficit under the restrictions;
   - **exercise choice:** no excluded equipment or contraindicated exercise (V3, V4);
   - **determinism:** the same input always gives the same plan (E2).
3. **Template simulation:** for every published template × 20 equipment and injury
   profiles, slots are fillable, V7 volumes hold, and V9 time estimates hold. It runs in CI
   on every template change (§4.4).
4. **Adaptive estimate:** synthetic users with a known true TDEE and logging noise (±10%
   per day, plus 15% systematic under-logging) converge to within ±7% of the *effective*
   TDEE within 21 days, and never move the target by more than 150 kcal a week.
5. **Personalisation:** a stubbed model returning (a) valid choices, (b) out-of-space
   choices, (c) malformed JSON shows the retry-then-deterministic behaviour (§6.4).
   Recorded real responses are replayed as fixtures.

---

## 15. Acceptance criteria

| FR | Accepted when |
|---|---|
| FR-N9 | Targets match the golden examples. Katch-McArdle is used whenever a confirmed InBody result from the last 90 days exists. Adaptive estimates are Pro only and pass the property tests. |
| FR-T1 | 150 catalogue exercises published, each with contraindications and a licence |
| FR-T2 | The starter plan is built in under 200 ms. A personalised plan arrives within 90 s, with the validator report in `snapshot`. |
| FR-T3/T4 | The workout screen's suggested loads follow §9 in 10 scripted sessions |
| FR-T5 | The weekly rules (§8) apply exactly as in the table over a 6-week simulated user, and every change can be undone |
| F15 | The target's explanation names the formula used and its inputs |

---

## Resolved questions

- **The activity consistency rule (§3.2), made exact (M5 S1, 2026-11-04).** Up to 3 planned
  days imply nothing above what the user chose; 4–5 days imply at least `moderate`; 6–7 days
  imply at least `active`. That matches the spec's example ("sedentary" with 4 or more days)
  and the PAL descriptions.
- **Sex not stated (§3.3).** The body-fat thresholds use the midpoint of the male and female
  values, as the Mifflin-St Jeor constant does: 34 % for the higher loss rate, 28.5 % for
  recomp.
- **"Reduce fat toward its minimum" (§3.4)** means down to 20 % of kcal, the energy-share floor.
  The 0.6 g/kg starting value can sit above it.
- **`engine/core/targets.py`** joins energy and macros into one call that returns the target
  and its stored `inputs` (E10, F15). It's pure like the rest of the core.
- **Choosing a template (§5 step 1), the gaps (M5 S3).** With no template at the user's level,
  the closest lower level is used and the plan records `level_relaxed` (an intermediate gets a
  beginner template rather than nothing). With nothing at or below the asked days, the nearest
  higher number of days is used.
- **"The next Monday" (§5 step 2)** is the first Monday after today; on a Monday it's a week
  away. Activation (§12) reschedules from the activation date anyway.
- **A slot keeps its exercise for the whole block.** Each template day is filled once and
  reused in every week, so progression (§9) always compares like with like.
- **V7 with an injury (§7).** A slot is dropped only when every exercise for it, its bodyweight
  fallback included, is contraindicated. Volume that falls short because of such a drop is a
  soft violation (with V17), not a hard one: otherwise an injured user gets no plan at all.
  Volume above the maximum stays hard, and deload weeks are exempt from the minimum.
- **Progression details (§9, M5 S4).**
  - Dumbbell loads are **per dumbbell**.
  - Kettlebells step to the next bell, **+4 kg** (the common bell sizes).
  - **Bands** progress like bodyweight: reps up to `r_max + 4`, then `progression_next`.
  - **The reduction** is 10 %, rounded to the equipment's step, and always at least one step.
    That lands inside §9.1's 5–10 % (70 kg barbell squat → 65 kg).
  - **A set logged without RIR** counts as RIR 0 for e1RM; for "at the top of the range",
    reps alone decide.
  - **A related exercise** means the same pattern and the same equipment class (barbell,
    dumbbells, kettlebell, machine/cable).
- **The service and the plan API (M5 S5).**
  - **Gym equipment:** a user who trains at the gym (`gym` or `both`) is planned as having
    every piece of equipment. `profile.equipment` describes what they have at home.
  - **The first plan is free:** `plan_regen` counts *re*generations, so a user's first plan
    ever uses no quota. Every later `POST /plans/generate` uses one unit.
  - **`training_weekdays`, when given, lists exactly `training_days_per_week` days.**
  - **Until personalisation (S9), Pro users get the starter plan too.**
  - **The starter plan is ready at once**, so `POST /plans/generate` records its job as
    already `succeeded`. The response keeps the `202 {job_id, plan_id}` shape that the
    personalised plan needs.
  - **Activation moves a plan that would start in the past forward by whole weeks**, so its
    weekdays stay the same. The target is written with `effective_from` = today (local).
  - **Drafts older than 7 days are deleted** by the daily `expire_plan_drafts` cron job.
- **Workouts and progress (M5 S6).**
  - `exercise_progress` is **recomputed from the user's completed workouts** whenever a
    completed workout is saved, edited or deleted, rather than incremented, so corrections
    and deletions leave it right.
  - **Locking (`01 §15.5`):** each exercise takes a transaction-scoped advisory lock, in
    `exercise_id` order, *before* its summary is read. Locking only the row would let two
    simultaneous completions each compute from a snapshot without the other's sets, and the
    second write would drop the first (a test reproduces exactly that).
  - **A personal record** (`progress_updates[].new_best_e1rm_kg`) is a raised best; a first
    session sets the baseline and isn't celebrated.
- **Weekly metrics, adaptive targets and block ends (M5 S8).**
  - **The adaptive slope is fitted to the daily weigh-in means, not to the trend weight**
    (§3.6). The EWMA lags a steady loss by about 10 days, so in a user's first weeks its slope
    over 21 days is ~40 % short, and the estimate misses by more than §14.4 allows. A
    least-squares line through the raw means is unbiased and already smooths the daily noise.
    The trend weight is still what's shown and stored (`trend_daily.trend_weight_kg`).
  - **§14.4 is a statistical claim.** With ±10 % logging noise, 15 % under-logging and daily
    weigh-ins scattered by 0.2 kg, ≥ 93 % of synthetic users land within ±7 % of the
    effective TDEE after 21 days (median error ~2 %). Twenty-one noisy weigh-ins leave a slope
    error of ~45 kcal/day, so a few always land outside; with 0.3 kg of scatter it's 87–95 %.
    The ±150 kcal/week limit is what keeps those few from moving the target far.
  - **When the adaptive estimate moves the target, the §8 calorie rows are skipped that
    week.** Both read the same weight trend; applying both would count it twice. The
    non-calorie rows (fewer days, deload, swap) still apply.
  - **The +100–150 / −100–150 ranges:** +100 when losing faster than 1.25 × the target rate,
    +150 above 1.5 ×; −100 when losing less than half the target rate, −150 when gaining;
    `build_muscle` with no gain over 3 weeks +100, +150 when losing.
  - **Weekly changes are made in place, with their own undo**, not as a new plan version: a
    calorie change is a `nutrition.target` from Monday (`method = 'adaptive'`), a deload
    brought forward edits next week's sessions. A new plan version would give every session
    a new id, and the sessions already done this block would stop counting as done.
    `POST /v1/coach/weekly-reviews/{week_start}/undo` (7 days) deletes the target row and
    restores the sets, RIR and flag recorded in the review's `changes`.
  - **Activating a superseded plan (the plan-level undo) keeps its dates**; only a draft moves
    forward to start today or later. Activation also drops targets dated after today, which
    belonged to the plan being left.
  - **Which week:** the 7 local days ending on the user's latest Sunday, so a user already in
    Monday when the 22:00 UTC job runs gets the week that just ended. A reviewed week is never
    redone.
  - **The A/B rotation** shifts the day order by one every second block (blocks 1–2 start on
    day A, 3–4 on day B). A block that fails validation, or whose template is no longer
    published, leaves the old plan active and is counted as skipped.
  - **Targets at a block end:** a free user's are a new formula baseline from the current
    weight; a Pro user's adaptive target carries over.
  - **Until M6,** every review is the `template` kind (`content/reviews/weekly_v1.yaml`); Pro's
    AI-written text arrives with the Batch API work.
- **Pro personalisation and the swap (M5 S9).**
  - **The job:** for Pro, `POST /plans/generate` reserves the plan id and queues
    `plan_personalise`; the app follows `GET /jobs/{id}` (up to 150 s) and then activates. With
    `FEATURE_PLAN_PERSONALISATION` off or no `ANTHROPIC_API_KEY`, Pro gets the starter plan at
    once, as before. Pregnancy mode never queues one (V13 refuses it at once).
  - **Every slot of the chosen template that has options must be filled**, and the reps are the
    template's exactly (V11 already requires it); the model chooses the exercise and the sets.
    Slots with no allowed exercise are dropped as in §5.
  - **V16 runs before the plan is built**: an exercise or template that isn't offered can't even
    be turned into a plan. Its messages are what the retry sends back.
  - **The retry turn** is the earlier answer (assistant), a short user turn, then the violations
    as a mid-conversation `system` message: the API takes a system message only after a user
    turn.
  - **An error, a timeout, a refusal or unparseable output falls back at once**; only
    violations get the second attempt, since the other failures don't improve on a retry.
    Every call is metered (`ops.ai_usage_event`, `plan_personalise`) at Opus 5.5 list prices
    ($4 / $20 per million tokens, cache reads $0.20, cache writes $5).
  - **Refusals use the API's server-side fallback** (`fallbacks: "default"`), so a safety
    decline is re-run on Anthropic's recommended fallback model inside the same call; the
    model that actually answered is what the usage row records.
  - **What the model sees:** the option space, the profile without body numbers (no weight,
    height or age), active memory facts, and the last 4 weeks per exercise.
  - **The fallback plan is saved as `starter`** (`generated_by = 'engine'`), with the attempts
    in `snapshot.personalisation` for the evaluation monitoring.
  - **The swap** updates the slot in every session dated today or later, in place, so sessions
    already done keep their ids and stay done. It rebuilds the plan and runs the full validator.
    New plans record each exercise's slot in `snapshot.slot_keys`; older plans are matched to
    their template day's slots by pattern. `pain` prefers exercises that don't load the same
    regions as the one that hurts.
  - **Not yet:** real recorded responses as fixtures (they need the staging key, an M5
    handoff; `tests/engine/fixtures/personalise_sample_v1.json` is hand-written in the same
    shape), and the app's swap screen (it arrives with the coach's plan proposals, M6).

---

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why not let Opus design the whole program? It knows a lot about training."**
A: It does, and it still can't be trusted with an unbounded output that has to respect
injuries, equipment, volume limits and calorie floors every single time. We let it choose
among options the engine has already made safe, and explain its choices. That's where
its judgement adds value (E5).

**Q: "Why 7,700 kcal per kg?"**
A: It's the standard approximation for fat-dominant loss. The adaptive estimate replaces
the assumption with each user's measured relationship between intake and weight change
(§3.6).

**Q: "Why cap protein using the weight at BMI 27?"**
A: Grams-per-kg rules were developed on people of ordinary weight. Applied to total body
weight at high BMI, they produce targets nobody can follow. A reference weight keeps the
target evidence-based and achievable (§3.4).

**Q: "What if a user under-logs their food?"**
A: The adaptive estimate becomes an *effective* expenditure for their way of logging, so
the targets keep producing the intended rate of change. The weekly review only raises
logging when the plausibility check fails (§3.6).

## COMMON MISTAKES

- **Calling the database or `date.today()` inside `engine/core`** (E2).
- **Letting a target date push the loss rate above the limit** (§3.3).
- **Treating a mild injury like no injury, or like a severe one** (V4, V5).
- **Inventing a starting load for an exercise the user has never done** (§5 step 5).
- **Counting secondary muscles as full sets** (V7).
- **Re-randomising exercise choices on every rebuild.** Plans must be stable (E2, the
  ranking hash).
- **Accepting the model's plan without checking it against the option space** (V16).
- **Adjusting calories every week by tiny amounts** (§8: changes under 50 kcal aren't
  made).

# Exercise catalogue safety review (prd/06 §11)

**Status:** development review written from the published evidence below, 2026-11-17. It is
**not** a clinical sign-off. The certified coach (O8) and, for the injury rules, a
physiotherapist must review it before launch; record that review in the table at the end.

## What was reviewed

All **220 exercises** in `content/exercises/*.yaml`: the 49 from the first development set and
171 added on 2026-11-17. Each one carries `contraindicated_regions`. The engine never gives an
exercise to a user who reported an injury in one of those regions (prd/06 §5); if nothing in a
slot is left, the bodyweight fallback is used, or the slot is dropped.

## Method

Flags are not chosen one exercise at a time. Each exercise lists the **movement features**
that load a joint (its tags, in `scripts/catalogue_spec.py`), and one **rule** per feature names
the regions that feature is unsafe for. Two exercises with the same movement therefore always get
the same flags, and a reviewer checks ~24 rules plus one tag list per exercise
(`exercise_flags.md`, generated) instead of ~2,000 individual yes/no choices.

**Direction of error:** a missing flag can hurt someone; an extra flag only narrows the choice.
So a rule applies whenever its mechanism is present at all, not only at heavy loads, and no
existing flag was removed without evidence that the exercise is itself used to *treat* that
region.

Evidence was gathered from PubMed/PMC through a literature search on 2026-11-17, preferring
systematic reviews and biomechanical studies of the exact exercise. Where no direct study was
found, the rule is marked **judgement** and listed for the reviewer.

## Background: where gym injuries happen

Across recreational and competitive lifting, the **shoulder, lower back, knee and wrist** account
for most injuries, and heavy loads, poor technique and too little recovery are the recurring
causes (Bonilla 2022, an integrative review of 39 studies, PMID 36232010; Kawa 2025, PMID
41209855; elite lifters: Raske & Norlin 2002, PMID 11912096). The rules are densest where the
injuries are.

## The rules

| Tag | Movement | Ruled out for | Evidence |
|---|---|---|---|
| `OVERHEAD` | Load pressed or held overhead | shoulder | Overhead pressing narrows the subacromial space; behind-the-neck pressing has caused bilateral anterior dislocation (Esenkaya 2000, PMID 20086631). Clinical modification guides restrict overhead work after shoulder injury (Fees 1998, PMID 9784824). |
| `ABOVE90` | Arm raised to 90°+ under load (raises, upright row, ropes) | shoulder | Lateral raises and upright rows above 90° were significantly associated with impingement signs in recreational lifters (Kolber 2014, PMID 24077379). Every raise in the catalogue tells the user to stop at shoulder height. |
| `SHOULDER_EXT` | Loaded shoulder extension behind the body (dips) | shoulder, elbow | Bench dips need the greatest shoulder-extension range of the dip variants; the authors flag dips for people with a history of shoulder pain (McKenzie 2022, PMID 36293792). Dips also load the elbow at full flexion. |
| `FLY` | Loaded horizontal abduction at end range (flyes, pec deck, pullover) | shoulder | Cable crossovers produced larger shoulder moments and less joint stability than bench pressing (Schütz 2022, PMID 35202059). End-range horizontal abduction stresses the anterior capsule (Fees 1998). |
| `PRESS` | Heavy horizontal pressing (bench and push-up variants) | shoulder | Grip width and scapula position change glenohumeral shear and acromioclavicular load in the bench press (Noteboom 2024, PMID 38974522); repeated heavy pressing has caused posterior labral injury (Bonaspetti 2022, PMID 35127190). |
| `HANG` | Pulling from overhead or hanging from a bar | shoulder | Full overhead elevation under body weight; pulldowns are always to the front (Kolber 2014; behind-the-neck variants excluded, see below). |
| `ROTATION` | Loaded end-range rotation (Arnold press) | shoulder | **Judgement**, from the same impingement mechanism as `ABOVE90`. |
| `PLANK` | Sustained body weight through the shoulder | shoulder | **Judgement**: closed-chain load on an injured shoulder. Kept from the first development set. |
| `HANDS` | Body weight on an extended wrist (hands on the floor) | wrist | Push-ups on a hyperextended wrist transmit more force through the wrist than on a neutral one (Polovinets 2017, PMID 28684196; distal radius load: Smith 2018, PMID 29945841). |
| `WRIST_LOAD` | Loaded wrist flexion/extension, or a straight bar that forces supination | wrist | Wrist curls and reverse curls load the wrist directly; resisted wrist extension is the provocative test in lateral elbow pain (PMC2944326). A straight curl bar fixes the forearm in full supination. |
| `FRONT_RACK` | Bar held across the front of the shoulders | wrist | **Judgement**: the front rack holds the wrist in end-range extension under load. |
| `ELBOW` | Loaded elbow flexion/extension isolation, heavy lockout | elbow | Curls, extensions and close-grip pressing load the elbow tendons directly; gripping overloads the common extensor origin in lateral elbow pain (PMC2944326). |
| `HINGE` | Loaded hip hinge (weight in the hands or on the back) | lower_back | Kettlebell swings and hinges produce substantial lumbar compression and shear (McGill & Marshall 2012, PMID 21997449); lumbar flexion in the deadlift increases with load (Shoji 2025, PMID 41195113). Load progression matters more than posture alone (Cherni 2026, PMID 42043083), but for a user who *reports* a back injury the hinge is excluded. |
| `AXIAL` | Heavy axial load on the spine while standing | lower_back | Barbell on the back or overhead compresses the lumbar spine; the low back is the most commonly injured region in lifters (Raske & Norlin 2002). |
| `SPINE_FLEX` | Repeated spinal flexion, side bending or twisting | lower_back | Repeated loaded flexion is the classic disc-loading pattern; flexion-based ab work is the first thing modified for back pain (McGill approach, reviewed in Laurin 2022, medRxiv 10.1101/2022.01.21.22269311). |
| `PRONE_EXT` | Spinal extension against load (back extensions, supermans) | lower_back | **Judgement**: loaded lumbar extension; kept from the first set (back extension, prone pulldown). |
| `THORACIC` | Heavy load held with the upper back bent forward | upper_back | Lower-thoracic and upper-lumbar flexion both increase with deadlift load (Shoji 2025). |
| `NECK_FLEX` | Neck flexion under effort (crunches, sit-ups), head-down inversion (pike) | neck | **Judgement**: no direct study found. Crunches and sit-ups pull the head forward under effort; the pike push-up loads the head-down position. |
| `TRAP_LOAD` | Heavy load hanging from the upper trapezius (shrugs) | neck | **Judgement**: the upper trapezius attaches to the cervical spine. |
| `KNEE_DEEP` | Loaded knee flexion past ~60° (squats, lunges, leg press, step-ups) | knee | Tibiofemoral and patellofemoral forces rise as the knee bends and peak near full depth; 0–50° is the range suggested for knee rehabilitation (Escamilla 2001, PMID 11194098); the squat produces more knee force than the leg press (Escamilla 2001, PMID 11528346). |
| `KNEE_OKC` | Loaded open-chain knee extension (leg extension) | knee | Loaded knee extension increased anterior tibial translation in ACL-deficient knees where a lunge did not (Norouzi 2013, PMID 24066288); open-chain patellofemoral stress (Cohen 2001, PMID 11476390). |
| `IMPACT` | Jumping, landing, running | knee, ankle | Achilles tendon load ranges from 0.5 body weights (seated heel raise) to 7.3 (single-leg hop) (Baxter 2021, PMID 32658037); strain is highest on hop landings (Devaprakash 2022, PMID 35142563). Landings load the knee in the same way. |
| `HIP_DEEP` | Loaded deep hip flexion or wide abduction (deep squats, sumo) | hip | People with cam-type femoroacetabular impingement squat with different hip and pelvis mechanics (Bagwell 2016, PMID 26432415; Catelli 2021, PMID 34568821). |
| `ACHILLES` | Standing loaded calf raise | ankle | Standing and loaded heel raises load the Achilles several times more than the seated version (Baxter 2021). **The seated calf raise is deliberately unflagged:** it is the lowest-load Achilles exercise and a standard rehabilitation step. |

## Left out of the catalogue on purpose

| Exercise | Why |
|---|---|
| Behind-the-neck press and pulldown | Case report of bilateral anterior dislocation (Esenkaya 2000); the front versions train the same muscles. Pulldown instructions say "never behind your neck". |
| Upright row to the chin | Above-90° upright rows are associated with impingement (Kolber 2014). The catalogue's cable upright row stops at shoulder height. |
| Kipping pull-ups, Olympic lifts, snatches, cleans | Need coaching that an app can't give; high injury risk for unsupervised beginners. |
| Jefferson curl, sissy squat, weighted neck work | Deliberate end-range loading of the spine or knee. |
| Hip adduction machine | Common in gyms, but the muscle vocabulary has no `adductors` (see gaps). |

## Changes to the first 49 exercises

The rules reproduce the first set's flags except for four:

| Exercise | Change | Why |
|---|---|---|
| Band pulldown | + shoulder | Same overhead pull as every other pulldown (`HANG`). |
| Leg press | + hip | Deep loaded hip flexion (`HIP_DEEP`), like the deep squats. |
| Plank | − lower back | Core-stability work, planks included, *reduces* pain and improves function in chronic low back pain (Nwodo 2022, systematic review of 14 RCTs, PMID 37092047). Side plank and dead bug were already unflagged. **Reviewer: confirm.** |
| Single-leg glute bridge | − lower back | Glute strengthening with lumbar stabilisation outperformed education alone for chronic low back pain (Rekha 2026, PMID 41773115); the two-leg bridge was already unflagged. **Reviewer: confirm.** |

No exercise's text, muscles or equipment changed.

## Checks run

- `python -m app.engine.content`: all 220 exercises valid, every reference and fallback resolves.
- **Plan validity across 1,680 profiles:** every injury region at mild and severe, five
  equipment kits (full gym, none, dumbbells and bench, bands and bar, kettlebell), four
  experience levels and 2–5 days a week. Every plan passed the validator, including the rule
  that no exercise is contraindicated for the user's injuries. One problem found and fixed on the
  way: classing Superman and the deadlifts as back-primary hinges pushed weekly back volume over
  the V7 maximum for some injured users; they now count as glute/hamstring hinges and Superman
  as back isolation.
- The full backend test suite.

## Known gaps for the reviewer

1. **Severity is per injury, not per flag.** A *moderate or severe* injury in a flagged region
   rules the exercise out; a *mild* one keeps it, ranked after safer options and with a caution
   note (`app/engine/core/selection.py`, V5). The app's exercise picker follows the same rule
   (hidden vs "Careful: works your knee"). What the flags can't express is that some movements
   are fine for a moderate injury and others aren't even for a mild one.
2. **Vocabulary:** no `adductors` muscle, and no `dip_bars`, `ez_bar`, `ab_wheel`, `landmine`
   or `treadmill` equipment. Dips, battle ropes, the sled and cardio machines map to `machines`;
   EZ-bar, landmine and plate work to `barbell`.
3. **Judgement rules** (`ROTATION`, `PLANK`, `FRONT_RACK`, `PRONE_EXT`, `NECK_FLEX`, `TRAP_LOAD`)
   have no direct study behind them.
4. **`other` region:** no exercise is flagged for it; a user reporting "other" gets no exclusions.
5. **Instructions** were written by us, short (3 steps), and not yet checked by the coach.

## Reviews

| Date | Reviewer (name, credentials) | Scope | Outcome |
|---|---|---|---|
| — | **Not reviewed yet.** Development review written 2026-11-17 from the evidence above. | 220 exercises, 24 rules | — |

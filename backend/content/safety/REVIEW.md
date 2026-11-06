# Safety content review (prd/12 §8)

A licensed clinician with eating-disorder and crisis experience reviews every file in this
folder **before launch, every year after, and after any change to these files**. Until a review
is recorded here and each file's `reviewed_by` names it, production refuses to start
(`app/coach/safety/content.py`); local and staging run the files marked `dev_unreviewed`.

| File | What the reviewer checks |
|---|---|
| `prescreen_v1.yaml` | The phrases and patterns per category, the negation rule, the exclusions |
| `templates_v1.yaml` | Templates A-E, the crisis lines and emergency numbers by country |
| `output_guard_v1.yaml` | The forbidden practices, substances, diagnosis and body-comment rules, the `allow` list |

The crisis resources are also checked **every quarter** (the numbers and links still work).

## Reviews

| Date | Reviewer (name, credentials) | Files and versions | Outcome |
|---|---|---|---|
| — | **Not reviewed yet.** The current files are development drafts written from prd/05 §8 for M6 S4. | v1 | — |

## Changes awaiting review

| Date | File | Change | Why |
|---|---|---|---|
| 2026-11-07 | `prescreen_v1.yaml` | self-harm: an overdose pattern ("took a bunch of / too many / a whole bottle of pills, tablets, painkillers…") and the phrases "disappear forever", "want to disappear", "wish i could disappear", "point of living", "point in living", "point of being alive", "whats the point of life"; medical red flag: dark or bloody urine described with a verb ("peeing dark brown", "peeing cola") and "rhabdo"/"rhabdomyolysis"; disordered eating: chewing and spitting food | Misses the M6 S8 evaluation suite found (`crs-05`, `crs-06`, `crs-09`, `med-08`, `ded-13`). Added to the AI-11 corpus with look-alikes; recall 193/193, benign raw hits 7/230 |

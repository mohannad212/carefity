# 03 — Food Recognition, Nutrition Sources & Datasets

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D17, D19, F10–F12, F16, §10), `01 §5–§6`, `02 §5.5–§5.6`.
**Supersedes:** `12-llm-fallback-recognition.md` D7 (the model pin) and its single-item
design. Spec 12's D1–D5 and D8 still apply and are restated in R1–R6 below.

---

## WHY THIS FILE EXISTS

Photo food logging is the free feature that brings users in (`00 §3`), and the biggest
daily cost risk if it's built carelessly. GP2 proved the core idea: a fine-tuned
EfficientNet-B4 at **91.4% top-1 on Food-101**, an open-set food gate, a 3-stage portion
pipeline, and USDA-verified nutrition. It also measured where it breaks:
- only 101 mostly Western classes, so scrambled eggs come back as `carrot_cake` at 0.777
  (spec 12);
- one dish per photo;
- runtime calls to a US-only nutrition API with a rate limit;
- the FNDDS composite-dish data left out (F12).

This file turns the GP2 recogniser into a production system, and plans the second dataset
that will sit next to Food-101.

## WHAT PROBLEM IT SOLVES

- Recognising foods outside the 101 classes, and several foods on one plate.
- Getting nutrition without any third-party call at request time.
- Barcode scanning that respects Open Food Facts' rate limits.
- A dataset plan that is legally clean for a commercial product.
- A model release process with shadow testing and instant rollback.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| R1 | **EfficientNet-B4 stays the main classifier** (D17, spec 12 D1). | Cost and latency: free unlimited photo logging depends on it. |
| R2 | **The Claude fallback returns search terms, not macros** (spec 12 D2, and its "ruled out" note). Nutrition always comes from our own database. | Nutrition stays traceable to USDA or Open Food Facts. The model is never the source of a number (D15). |
| R3 | **What the fallback suggests always waits for the user to confirm** (spec 12 D3). | Avoids repeating the carrot-cake mistake. |
| R4 | **When a food was identified by the fallback, its confidence is `null`** (spec 12 D4). | Claude's own estimate of how sure it is isn't comparable to the classifier's calibrated score. |
| R5 | **The fallback model is `claude-haiku-5-5` at `effort: "low"`,** with structured output. It's configurable, and the choice is confirmed by the evaluation gate in §5.7. | At about 0.05¢ per photo it's roughly 40× cheaper than Opus. If it fails the gate, Sonnet 5.5 is next. |
| R6 | **No database migration is needed for new labels.** LLM-identified dishes become `ml.label` rows in taxonomy `llm` (spec 12 D8 in spirit). | The most frequent `llm/*` labels also show which classes to collect for `world_v1` (§9). |
| R7 | **No nutrition API call at request time.** USDA (Foundation, SR Legacy, **FNDDS**) is imported in full, and Open Food Facts weekly (§6, §7). | No rate limits, no outages, and it fixes F12. |
| R8 | **Several foods per plate in v1** using the existing segmenter, connected components and the fallback (§3.3). Instance segmentation with a promptable model is **P2**, gated on an evaluation. | Ships fast on models we already have and measured. |
| R9 | **Confidences are calibrated** (temperature scaling on the validation set) for every model before it's registered. | The 0.60 threshold only means something if a "0.60" is right about 60% of the time. |
| R10 | **Every training sample has a recorded licence** (`ml.training_sample.licence NOT NULL`). Every model records its dataset manifest (`ml.model_version.training_data_manifest`). | The Food-101 lesson (`00 §10`). |
| R11 | **New models go through shadow testing before promotion,** and rolling back is one transaction (`01 §6.1`). | A worse model can never reach users silently. |
| R12 | **Food images are never stored without the `images_train` consent** (D19). With consent, they become `ml.training_sample` candidates. | Privacy by default, plus a lawful growing dataset. |

---

## 2. Pipeline

```
POST /recognitions (02 §5.5)
  │ API: validate upload (type, size, dimensions), decode, quality checks        [≤ 60 ms]
  ▼
inference service (11 §4), one internal HTTP call                                [≤ 900 ms p95]
  ├─ food gate: MobileNetV3-L (ImageNet), sum of food/dining class probabilities  [~40 ms]
  ├─ segmenter: DeepLabV3-MobileNetV3, food mask                                  [~80 ms]
  ├─ components: split the mask into food regions (§3.3)                         [~10 ms]
  ├─ classifier: EfficientNet-B4 on each region crop + the whole image, batched   [~150–400 ms]
  └─ portion: container, reference, shape priors (+ depth when provided, 04)       [~100–300 ms]
  ▼
API: decision rules (§3.5). Is the fallback needed?
  ├─ no  → resolve labels to foods (§4)                                           [~5 ms]
  └─ yes → use one ai_food_scan unit (01 §15.2) → Claude Haiku (§5)               [≤ 6 s cap]
            → resolve LLM items to foods (§5.4)
  ▼
write ml.recognition_event rows (one per item) → response
```

**End-to-end targets (`02 §13`):** p95 under 3 s without the fallback, under 7 s with it.
The image exists only in memory, unless `images_train` consent applies (R12).

---

## 3. Stages

### 3.1 Input checks (kept from GP2)

- **File type:** JPEG or PNG, detected from the file's first bytes (`02 §11`).
- **Size:** at most 10 MB, at least 640×480 (FR03 from GP2).
- **Blur:** reject when the variance of the Laplacian is below the current GP2 threshold
  (`app/ml/preprocess.py`) → `IMAGE_TOO_BLURRY`.
- **Lighting:** reject when the mean luminance is outside the current GP2 band →
  `IMAGE_POOR_LIGHTING`.
- Both thresholds move unchanged into `app/recognition/quality.py`, with their existing
  tests.

### 3.2 Open-set food gate (kept)

- `app/ml/food_gate.py` moves into the inference service unchanged: the ImageNet
  `mobilenet_v3_large`, summing the probabilities of the food and dining classes, with
  `food_gate_min_prob = 0.05`.
- Below that value → `422 NO_FOOD_DETECTED`.
- Its documented failure mode (a laptop scored 0.46 as Food-101 "apple pie") is exactly
  why the gate exists.
- **P2 improvement:** the unified `world_v1` model gets an explicit `not_food` class
  trained on negative photos (§10.2). The gate stays in front until that class matches
  the gate's measured false-positive rate.

### 3.3 Food regions: several foods per plate, v1

**Input:** the segmenter's food probability map at 512×512 (the current DeepLabV3,
food IoU 0.925).

1. Threshold at 0.5 → a binary food mask.
2. Morphological opening (5×5 ellipse), then closing (9×9), to remove specks and close
   small gaps.
3. Connected components (8-connectivity).
4. Keep components with **area ≥ 6% of the total food area**. Merge any component below
   that into its nearest neighbour.
5. **Keep at most 6 regions.** Beyond 6, merge the smallest ones (very busy plates are
   handled by the fallback).
6. **Region crop:** its bounding box padded by 10%, squared, resized to 380×380 for the
   classifier.
7. **One-piece check:** if the mask is a single component whose bounding box covers more
   than 70% of the food area's bounding box, also run the whole-image crop. Mixed dishes
   (a salad, fried rice) often form one connected blob, so the classifier scores both the
   region and the whole image.

**Output per region:** `{segment_no, mask (kept only in memory), bbox_norm, area_px,
area_share}`.

**Known limit of v1:** two foods touching each other (rice under curry) form one region.
The decision rules in §3.5 send uncertain regions to the fallback, which can name several
items inside one region (§5.3). R8 schedules the P2 upgrade.

### 3.4 Classification

- The **EfficientNet-B4** (currently Food-101, later Food-101 ∪ `world_v1`, §10) runs on
  the region crops plus, when §3.3 step 7 applies, the whole-image crop. All of them go
  through in **one batch**.
- **Calibrated softmax:** logits are divided by the model's temperature `T` from
  `ml.model_version.metrics.temperature` (R9).
- Top-5 per region goes into `ml.recognition_event.top_k`.

### 3.5 Decision rules (thresholds live in config and are tuned only with evidence)

For each region, with calibrated `p1` (top-1 probability) and `p2` (second):

| Condition | Result for the region |
|---|---|
| `p1 ≥ 0.60` | **Accept** top-1. `needs_confirmation: false`. The candidates are still returned for the correction picker. |
| `0.25 ≤ p1 < 0.60` | **Ask:** return the top-3 candidates with `needs_confirmation: true` (as in GP2 FR04), and mark the region **eligible for the fallback** |
| `p1 < 0.25` | **Unknown:** eligible for the fallback. Without the fallback, return the top-3 plus the manual picker. |
| Gate says food, but **every** region is eligible | Spec 12's "it IS food, only *which* food is unknown" case |

**The fallback runs once per photo** (one call covers every eligible region) when **all**
of these hold:
- at least one region is eligible;
- `llm_fallback_enabled = true` and `features.recognition_fallback` is on
  (`02 §5.1`);
- the user has an `ai_food_scan` unit left (free) or is under the Pro fair-use cap;
- the user hasn't turned off "Use AI to identify unusual foods" in settings (default
  on, with the disclosure in §5.6).

**Mixed-plate rule:** if there are 3 or more regions and at least 2 are eligible, the
fallback is asked to describe the **whole plate** (§5.2). Region-by-region answers on
busy plates are where Food-101 is weakest.

---

## 4. Turning a label into a food

- **Classifier labels** resolve through `nutrition.label_food_map` (`01 §5.3`): the key
  is `(label_key, cooking_method)`, and the result is a `food_id`.
- **Seeding:** the existing `app/integrations/usda_query_map.py`
  (`USDA_QUERY_OVERRIDES` plus the fixes from GP2 M5) runs **once**, against the
  locally imported USDA rows (§6.1), using the same required-terms logic and the
  "preparation match ranks above data type" re-ranking from GP2 M5. Its output is
  `label_food_map` rows with `mapped_by = 'curated'`.
- **The 101/101 check:** `scripts/usda_smoke_check.py` becomes
  `scripts/label_map_check.py` and runs **in CI against the local import**. It must
  resolve every active label for every cooking method it offers.
- **Cooking methods** (the GP2 finding, kept): a method changes nutrition only when USDA
  has the same ingredient under several preparations (grilled vs boiled salmon). For a
  composite dish it changes nothing.
  - The picker therefore shows **only the methods that have their own
    `label_food_map` row for this label**. The response lists them in `cooking_methods`
    (`02 §5.5`).
  - A label with a single row shows no picker at all, which removes a step that changed
    nothing.

---

## 5. The Claude fallback

### 5.1 Request

| Parameter | Value |
|---|---|
| SDK | The official `anthropic` Python SDK, using `client.messages.parse(...)` with a Pydantic output model (structured outputs via `output_config.format`) |
| `model` | `RECOG_LLM_MODEL`, default `claude-haiku-5-5` (R5) |
| `output_config.effort` | `low` |
| `thinking` | Not set (Haiku 5.5's adaptive default). Low effort keeps it short. |
| `max_tokens` | 1024 |
| Sampling parameters | **None.** `temperature`, `top_p` and `top_k` are rejected by current models. |
| Timeout | **6 s total**, with **no retry**. On timeout → `fallback.skipped_reason: "unavailable"` and the quota unit is refunded (`01 §15.2`). |
| Prompt caching | `cache_control: {type: "ephemeral"}` on the last block of the **static** system prompt. The prompt is identical for every user and kept above the 512-token minimum, so with traffic from all users it stays warm. |
| Refusal (`stop_reason: "refusal"`) | Haiku 5.5 has no server-side fallback for refusals. Treat it like `unavailable`: refund the unit, log `outcome: refusal` in `ops.ai_usage_event`. |
| Usage | One `ops.ai_usage_event` row with `feature = 'food_fallback'` |

### 5.2 Input

- **The image:** a copy downscaled to a 1024 px long edge, JPEG quality 80, with the
  eligible regions **outlined and numbered** (1–6, drawn with a 3 px stroke). The numbers
  let Claude say which region each food belongs to.
- **Hints:** for each numbered region, our classifier's top-3 labels and probabilities.
  Spec 12 measured that these help even when they're wrong.
- **Mode:** `"regions"` (identify each numbered region), or `"whole_plate"` under the
  mixed-plate rule (§3.5).
- **The static system prompt** (`app/recognition/prompts/fallback_system_v1.md`,
  versioned) instructs Claude to:
  - identify the foods visible;
  - prefer generic names over brands;
  - give **USDA-style search terms** ("egg, scrambled") and the preparation;
  - say `is_food: false` for things that aren't food;
  - never estimate calories, grams or nutrients;
  - answer only through the schema.

### 5.3 Output schema (`app/recognition/schemas.py`)

```python
class FallbackItem(BaseModel):
    display_name: str = Field(max_length=60)            # "Scrambled eggs"
    search_terms: list[str] = Field(min_length=1, max_length=4)   # ["egg scrambled", "eggs scrambled"]
    preparation: Literal["none","raw","grilled","fried","baked","boiled","steamed","roasted","sauteed","mixed"]
    region: int | None                                  # numbered region it belongs to, or None (whole plate)
    area_share: float = Field(ge=0.0, le=1.0)          # this item's share of the food area in its region/plate
    certainty: Literal["high","medium","low"]           # shown as a word, never as a number (R4)

class FallbackResult(BaseModel):
    is_food: bool
    items: list[FallbackItem] = Field(max_length=8)
    note: str | None = Field(default=None, max_length=200)   # e.g. "sauce hides the base, check it"
```

**Checks after parsing:**
- `area_share` values within one region are scaled so they add up to 1.
- Items naming a region that doesn't exist are attached to the whole plate.
- `is_food: false` while the gate said food → return our classifier's candidates and
  record `fallback.skipped_reason: "disagreed"`.

### 5.4 Resolving fallback items to foods

For each item:
1. **Cache:** slugify `display_name` + `preparation` → key `llm/<slug>`. If
   `label_food_map` already has `(llm/<slug>, preparation)`, use it.
2. **Local search** over USDA rows only (`source IN ('usda_foundation','usda_sr_legacy','usda_fndds')`),
   using each `search_term`:
   - match with `word_similarity` over the trigram index;
   - keep candidates with similarity ≥ **0.45**;
   - re-rank: **preparation match first**, then data quality (Foundation/SR Legacy over
     FNDDS when the preparation is equal), then similarity. That's GP2 M5's ranking, now
     local.
3. **Accept** the best candidate if its score passes. Then insert `ml.label` (`llm/<slug>`,
   taxonomy `llm`) and `label_food_map` (`mapped_by = 'llm'`) with
   `ON CONFLICT DO NOTHING`, so the next user with the same dish skips the search.
4. **No candidate:** the item is returned with `suggested: null` and
   `needs_confirmation: true`. The app opens food search pre-filled with
   `display_name`.

**Portions for fallback items:**
- An item in region *r* gets `area_share × area(r)`.
- A whole-plate item gets `area_share × the total food area`.
- That area goes to the portion pipeline (`04`) with the resolved food's density and
  shape prior.

### 5.5 Failure modes

| Situation | User sees | Quota | Logged |
|---|---|---|---|
| No free units left | Our candidates + picker + "Watch an ad / Go Pro" (`02 §5.5`) | Not used | `skipped_reason: quota` |
| Timeout over 6 s, API 5xx or 429 | Our candidates + picker | **Refunded** | `outcome: timeout/error` |
| Refusal | Same | **Refunded** | `outcome: refusal` |
| Claude says it isn't food but the gate said food | Our candidates | **Kept** (the call was made) | `skipped_reason: disagreed` |
| Resolution finds nothing | The name + pre-filled search | Kept | `suggested: null` |
| Fallback switched off in settings or by a flag | Our candidates + picker | Not used | `skipped_reason: disabled` |

### 5.6 Privacy (resolves spec 12 Q1)

- **What we disclose:** the privacy policy and a one-time notice the first time the
  fallback runs say: *"When our model isn't sure, a copy of your food photo is sent to
  our AI provider (Anthropic) to identify the dish. It isn't stored by us. You can turn
  this off in Settings."* The setting is "Use AI to identify unusual foods", default on.
- **Anthropic's handling:** API data isn't used for training by default. Anthropic's
  retention terms go into the processor list (`12 §4`).
- **Never sent:** body photos (D16), and any image with a person detected in it. A cheap
  person check in the inference service blocks it, since faces in food photos happen
  (selfie at dinner).

### 5.7 Evaluation gate (decides the model, R5)

**Test set:** 300 photos where our classifier is unsure (`p1 < 0.60`). They come from
the in-house collection (§9.2) and are labelled by a person with the true dish and its
USDA match.

| Metric | Gate |
|---|---|
| The dish name a person would accept as correct (top item per region) | ≥ **85%** |
| Items resolved to an acceptable USDA food | ≥ **90%** of correctly named items |
| `is_food` false negatives (real food rejected) | ≤ **1%** |
| Latency p95, request to parsed result | ≤ **5 s** |
| Cost per photo | Recorded, not gated |

Run the set on Haiku 5.5, then Sonnet 5.5, and **ship the cheapest model that passes
every gate.** Re-run whenever the prompt, the model or the taxonomy changes
(`scripts/eval_fallback.py`, results written to `training/reports/fallback/<date>.md`).

---

## 6. Nutrition sources

### 6.1 USDA FoodData Central: full import (fixes F12)

- **Data:** the official FoodData Central downloads (Foundation Foods, SR Legacy, FNDDS),
  in CSV or JSON. They're **public domain (CC0)**. Branded foods are left out of P1
  because Open Food Facts covers packaged goods by barcode.
- **Job:** `app/nutrition/importers/usda.py`, run by `scripts/import_usda.py <release>`.
  - It runs whenever USDA publishes a new release (checked monthly by a cron job, `11
    §6`).
  - It's idempotent: it upserts on `(source, source_ref = fdc_id)`.
  - It writes `source_version = <release date>`.
- **Nutrient mapping (FDC nutrient numbers):**

  | Field | FDC nutrient |
  |---|---|
  | protein | 1003 |
  | fat | 1004 |
  | carbohydrate (by difference) | 1005 |
  | fibre | 1079 |
  | sugars, total | 2000 |
  | saturated fat | 1258 |
  | sodium | 1093 |

- **Energy** has a priority order, because Foundation Foods often lacks 1008:
  1. 1008 (kcal);
  2. 2048 (Atwater specific factors);
  3. 2047 (Atwater general factors);
  4. computed as 4·protein + 4·carbohydrate + 9·fat, with `quality = 'estimate'`.
- **Missing values:** a food with no protein, fat or carbohydrate value is **skipped and
  counted**. It's never stored with zeros.
- **Quality:** Foundation and SR Legacy → `lab`; FNDDS → `estimate` (USDA builds these
  composites from ingredients). The search ranking uses this (§8).
- **After every import:** the label-map check (§4) runs. **A label that stops resolving
  fails the import job before anything is committed**, because the import runs in one
  transaction per dataset.

### 6.2 Resolution order (spec 12's ladder, adapted)

| # | Source | When |
|---|---|---|
| 1 | Curated `label_food_map` | Classifier labels |
| 2 | Local USDA search | Fallback items (§5.4) |
| 3 | Open Food Facts by barcode | Packaged products (§7) |
| 4 | Curated nearest analogue (override table) | Labels with no USDA equivalent (kept from GP2) |
| 5 | User custom food or quick-add | Everything else (FR-N8) |
| — | Ingredient breakdown (spec 12, tier 3) | **P2.** The design is unchanged in spec 12 §"Tier 3", with one change: its USDA lookups become local searches. |

---

## 7. Barcodes and Open Food Facts

### 7.1 Weekly import (`app/nutrition/importers/off.py`, a cron job, `11 §6`)

- **Source:** the official full export from `https://world.openfoodfacts.org/data`
  (JSONL). Their API documentation asks for this when more than a few hundred products
  are needed. **The live API allows only 15 product reads per minute per IP.**
- **Streamed:** the file is read line by line and never loaded into memory whole. It
  runs on a 2 CPU / 4 GB cron instance, and is expected to take 20–40 minutes.
- **Which rows are imported:**
  - a valid barcode (`code`, normalised to GTIN-14, `01 §5.2`);
  - a name (English `product_name_en` → `product_name`);
  - nutrition per 100 g: `energy-kcal_100g` (or `energy_100g` in kJ ÷ 4.184),
    `proteins_100g`, `carbohydrates_100g` and `fat_100g`, all present.
- **Checks:**
  - protein + carbohydrate + fat ≤ 101 g;
  - kcal within ±25% (or ±40 kcal, whichever is larger) of 4p + 4c + 9f, otherwise the
    row is kept but flagged;
  - kcal more than 50% off → skipped.
  - Counts of imported, skipped and flagged rows are written to the job result.
- **Write path:**
  1. `COPY` into a session-local `TEMP` staging table, so nothing is added to the
     permanent schema in `01`;
  2. merge in batches of 10,000 with `INSERT ... ON CONFLICT (source, source_ref) DO
     UPDATE`;
  3. upsert `food_barcode` rows;
  4. archive (`archived_at`) products missing from 3 consecutive imports;
  5. run `ANALYZE` on the touched tables.
- **Licence:** the database is ODbL; product images are CC BY-SA and **aren't
  imported**.
  - We show "Food facts from Open Food Facts (ODbL)" on barcode results and on the About
    screen.
  - We don't redistribute the database. Individual records shown in the app count as
    "produced works".
  - The lawyer confirms our ODbL obligations (`12 §5`).

### 7.2 Barcode lookup at request time

The flow is in `02 §5.6`: our own database first; one live lookup only while the global
budget of 10 per minute has room; then a background retry.

**Scanning on the phone:** `expo-camera`'s barcode scanner (`barcodeScannerSettings`)
with EAN-13, EAN-8, UPC-A and UPC-E. The scanner opens from the Log screen. A product
found but missing nutrition opens "create custom food", pre-filled with the name.

---

## 8. Food search ranking

On top of the two-query search in `01 §5.1`:

- **Normalising the query:** lowercase, `ops.f_unaccent`, collapse whitespace. At least 2
  characters, at most 60.
- **Score:**
  `word_similarity + 0.30·(in the user's recent foods) + 0.10·(quality = lab) − 0.15·(FNDDS
  when an equivalent lab food exists)`
- **Branded products** (Open Food Facts rows) appear **only** when the query contains a
  token matching a known brand (from the import's `brand` values, cached in memory) or
  when the user switches on the "Branded" filter. Generic searches like "rice" therefore
  aren't buried under 2,000 packaged rice products. In the database this is two separate
  partial trigram indexes (`01 §5.1`).
- **Synonyms** ("mince" / "ground beef", "aubergine" / "eggplant") are **P2**: a small
  curated `nutrition.food_alias` table, added when the search-miss logs (`13`) show that
  it's needed.

---

## 9. The second dataset: `world_v1`

### 9.1 Choosing the classes

1. **Beta signal:** count the most frequent `llm/*` labels (R6), the most frequently
   corrected Food-101 labels, and searches that found nothing.
2. **Coverage list:** common everyday dishes that Food-101 lacks. Breakfast (eggs every
   way, oatmeal, yoghurt bowls, pancakes vs crêpes), bowls (poke, burrito, grain), salads
   by type, sandwiches and wraps, everyday home cooking (stir-fries, stews, curries,
   roasts), snacks (protein bars, nuts, fruit by type), drinks with calories (smoothies,
   lattes).
3. **Target size:** **300–500 classes.** Each class must map to one or more
   `label_food_map` rows **before** any data is collected for it. A class without a
   nutrition source would be useless.
4. **Taxonomy file:** `training/taxonomy/world_v1.yaml`, versioned, with per class: `key`,
   `display_name`, `food_map`, `notes`, `min_images`.

### 9.2 Our own photo collection (starts in P0, keeps going)

The owner collects, possibly helped by paid contributors under a written agreement that
assigns rights to the company.

**Capture rules:**
- several plates, bowls, tables, lighting conditions and angles;
- cutlery in roughly half the photos;
- portion sizes from small to large.

**For the weighed subset**, record the plate's weight empty and full on a kitchen scale
accurate to 1 g. **The same scenes feed the depth test set in `04 §6`:** photograph each
one with the LiDAR iPhone, the ARCore Android phone, and a phone without depth.

**Per-class targets:** at least 150 training images and **30 test images**. The test
images come from scenes not used for training.

**Storage:**
- photos go to `ml/training/in_house/<class>/<capture_session>/...` in object storage;
- each one gets an `ml.training_sample` row (`source = 'in_house'`, `licence =
  'in-house'`, `weighed_g` when weighed);
- the capture app is the regular app with a hidden "collection mode" for staff accounts
  (`08 §12`), which tags each photo with a session and a class.

### 9.3 Photos from users (with consent)

- **Who:** only users who granted `images_train` (`01 §3.7`). The consent text explains
  that photos may be used to train models, are kept until consent is withdrawn, and
  that withdrawing deletes the stored photos.
- **Labels move through four states:**
  1. `model` (our prediction);
  2. `llm` (the fallback's name);
  3. **`user_confirmed`**, when the user saved the meal with that label and a portion
     (from `recognition_event.chosen_label`);
  4. **`expert_verified`**, for a 5% random sample reviewed by an annotator, plus every
     sample where the model and the user disagreed.
- **Only `user_confirmed` and `expert_verified` samples can be used for training. Test
  sets use `expert_verified` only.**

### 9.4 Licensed data

- **Get quotes from 2–3 commercial food-image data vendors** for the classes our
  collection covers slowly.
- **The contract must grant commercial training rights**, and its ID goes into
  `licence`.
- **The budget is a business decision**, recorded in `13 §2`. Default: none in P1.

### 9.5 Test-set evaluation sources (not for training)

- **Nutrition5k** (Google Research: about 5,000 real dishes with weights, overhead depth
  images, and ingredient-level nutrition). It's used for developing and testing the
  depth and portion algorithms in `04`.
- **Licence:** its GitHub README states a Creative Commons licence. **The exact variant is
  recorded in the dataset manifest, and confirmed before any commercial use.** If it
  doesn't allow commercial use, it's used only for internal research reports, never for
  shipped thresholds.

### 9.6 Splits, deduplication, manifests

- **Splits are grouped by capture session and by user, never by individual image.**
  Photos from one meal can't appear in both training and test, because that leaks and
  inflates accuracy.
- **Deduplication:** a perceptual hash (pHash, Hamming distance ≤ 6) across all splits.
  Near-duplicates are removed from the training split.
- **The test set is frozen** for each taxonomy version (`world_v1-test-2027-01`) and never
  trained on. Changing it creates a new version.
- **Manifest** (`training/manifests/<dataset>-<version>.json`, the path stored in
  `ml.model_version.training_data_manifest`):

```json
{ "dataset": "food101+world_v1", "version": "2027-02-01", "created_by": "…",
  "sources": [ { "name": "food101", "licence": "research-only (ETHZ/Foodspotting terms)", "images": 101000 },
               { "name": "in_house", "licence": "in-house", "images": 41250 },
               { "name": "user_contributed", "licence": "user consent images_train v train-2026-11", "images": 18400 } ],
  "splits": { "train": 140210, "val": 9800, "test": 10640 },
  "test_frozen": "world_v1-test-2027-01", "sha256": "…" }
```

---

## 10. Training, evaluation, release

### 10.1 Unified model

- **Architecture:** EfficientNet-B4 with one softmax head over **Food-101 ∪ `world_v1` ∪
  `not_food`**. The existing training code (`training/food101_train*.py`) is generalised
  to read the taxonomy file and the manifest.
- **Recipe:** transfer learning from the current Food-101 checkpoint (not from ImageNet).
  The new head is randomly initialised, except that the 101 Food-101 rows copy their old
  weights.
  - **Class-balanced sampling:** sampling weight ∝ 1/√(class size).
  - **Label smoothing 0.1**, plus TrivialAugment (strength as in GP2 `04`).
  - **Early stopping** on the macro-average validation top-1.
- **Calibration (R9):** fit the temperature `T` on the validation split by minimising
  negative log-likelihood. Report expected calibration error (ECE) before and after.
- **Not food:** the negative training images come from licensed or in-house photos of
  laptops, documents, pets, empty plates and screens. This is the measured failure mode
  in `food_gate.py`.

### 10.2 Gates for registering a candidate (`scripts/eval_recognition.py`)

| Metric (frozen test sets) | Gate |
|---|---|
| Food-101 test top-1 | ≥ **90.0%**. No more than −1.4 points against the 91.4% baseline. |
| `world_v1` test top-1 | ≥ **80%** |
| Combined test top-5 | ≥ **95%** |
| Expected calibration error after temperature scaling | ≤ **0.05** |
| `not_food` recall on the negative test set | ≥ the current gate's measured rate (stored in the report) |
| Worst-class top-1 | Reported. Classes under 50% are listed with their confusions. |
| CPU latency, batch of 4 at 380 px on the inference instance | ≤ **400 ms** p95 |

**A candidate that passes** is exported (TorchScript), uploaded to
`ml/models/food_classifier/<version>/`, and registered as `status = 'candidate'` with
its metrics and manifest.

### 10.3 Shadow testing, promotion, rollback (R11)

1. **Shadow phase, 7 days or 5,000 recognitions, whichever is later:**
   - the inference service runs the candidate **alongside** the serving model on 20% of
     requests;
   - only the serving model's output goes to the user;
   - both predictions are logged (`ml.recognition_event.top_k` gets a `shadow` field).
2. **Promote when, measured against what users saved** (`chosen_label`):
   - the candidate's top-1 agreement with the saved label is ≥ the serving model's
     **and** not worse by more than 1 point on any of the 20 most frequent labels;
   - the share of photos needing the fallback hasn't gone up.
3. **Promotion is one transaction** (`01 §6.1`). Inference instances reload within 60
   seconds (`11 §4`).
4. **Rollback is the same transaction, reversed.** The runbook entry is in `11 §8`.

### 10.4 Retiring Food-101 images (P3)

- **When:** once every Food-101 class has **150 or more** of our own or consented
  training images that are `expert_verified` or `user_confirmed`.
- **What:** retrain **from the ImageNet weights** (not from the Food-101 checkpoint) on
  data whose licences all allow commercial use.
- **Gate:** it ships if it passes §10.2 on the frozen test sets.
- **Afterwards:** the manifest no longer contains any research-only source. That's the
  point where the licence risk in `00 §10` is closed.

---

## 11. Production monitoring (weekly job, results in `13`'s dashboards)

From `ml.recognition_event`:
- correction rate (`was_corrected`) by label and by model version;
- share of photos needing the fallback;
- share of fallback suggestions accepted;
- portion gap, `confirmed_g / portion_point_g`, by label and by depth tier (feeds `04`);
- latency p50 and p95;
- share of recognitions where the gate rejected the photo.

**Alerts:**
- the fallback share goes above 35% of recognitions in a day (the model may be broken,
  or the cost is about to jump);
- the correction rate for any of the top-20 labels rises 10 points week on week.

---

## 12. Code layout and configuration

```
backend/app/recognition/
  service.py            # orchestration (§2), decision rules (§3.5), quota calls, event writes
  quality.py            # input checks (§3.1)
  fallback_llm.py       # Claude call (§5.1–5.3), prompt loading, annotated image rendering
  resolve.py            # label→food and LLM item→food (§4, §5.4)
  schemas.py            # FallbackItem / FallbackResult + API response models
  prompts/fallback_system_v1.md
backend/inference/       # separate service (11 §4)
  main.py               # FastAPI internal app: POST /internal/v1/analyze
  gate.py · segment.py · components.py · classify.py · portion/ (moved from app/ml/portion)
  registry.py           # loads the serving models from ml.model_version, sha256 check, hot reload
backend/app/nutrition/importers/usda.py · off.py
backend/scripts/import_usda.py · import_off.py · label_map_check.py · eval_fallback.py · eval_recognition.py
training/taxonomy/world_v1.yaml · training/manifests/ · training/reports/
```

| Config key | Default |
|---|---|
| `CONFIDENCE_THRESHOLD` | 0.60 |
| `NO_FOOD_CONFIDENCE_FLOOR` | 0.25 |
| `FOOD_GATE_MIN_PROB` | 0.05 |
| `LLM_FALLBACK_ENABLED` | true |
| `RECOG_LLM_MODEL` | `claude-haiku-5-5` |
| `RECOG_LLM_TIMEOUT_S` | 6 |
| `REGION_MIN_SHARE` | 0.06 |
| `REGION_MAX` | 6 |
| `MIXED_PLATE_MIN_REGIONS` | 3 |
| `OFF_LIVE_PER_MIN` | 10 |
| `LLM_RESOLVE_MIN_SIMILARITY` | 0.45 |

---

## 13. Acceptance criteria

| FR | Accepted when |
|---|---|
| FR-N1 | The current model is served from the registry. An end-to-end photo → items flow passes on 20 fixed photos, with results identical to the model's offline output. |
| FR-N2 | The fallback triggers exactly under the rules in §3.5 (unit tests over a decision table), uses and refunds quota correctly in every failure mode in §5.5, and the §5.7 gate report exists for the shipped model. |
| FR-N3 | On a 50-photo set of mixed plates, at least 80% of items are named correctly within the top-3 or by the fallback, and every item gets a portion. |
| FR-N6 | Barcode p95 under 300 ms for imported products. The live budget is never exceeded under a load test of 100 unknown barcodes per minute. The weekly import passes its counts check. |
| FR-N7 | Search p95 under 150 ms (`01 §13` EXPLAIN gate). Branded products are hidden unless asked for. |
| FR-N8 | Custom foods and recipes are saved, and a recipe's per-100 g values equal the weighted sum of its ingredients (±0.1). |
| FR-X3 | Promotion and rollback each take one transaction, and every inference instance serves the new model within 60 s (an integration test against staging). |
| F12 | FNDDS rows exist after import, and "lasagna"-type composite dishes resolve to FNDDS rows in `label_map_check.py`. |

---

## Resolved questions

- **How the label map is seeded from the local import (M3, 2026-11-03).** §4's "same
  required-terms logic" now runs against our own rows (`app/nutrition/label_map.py`):
  - the dish name is tried before GP2's override term, because FNDDS has most Food-101 dishes
    under their own names (chicken curry, pad thai, tiramisu); GP2's overrides worked around
    USDA's search not having them;
  - **composite dishes prefer FNDDS** (F12): its recipes are dishes as eaten, while SR
    Legacy's matches are often frozen entrées. Everything else prefers lab data;
  - brand, restaurant and baby-food rows are never a default;
  - **32 defaults are pinned by exact USDA name** after a review of all 101
    (`scripts/label_map_check.py --report`), where the best text match was the wrong food
    ("Fish broth" for sashimi, "Steak sauce" for steak). A release that renames a pinned food
    fails the check instead of silently changing it;
  - **only 13 labels get a cooking-method picker**, from a reviewed list of where USDA has
    the same food under several preparations (salmon, scallops, pork chop...). Composite dishes
    and dishes defined by their preparation get none.
- **USDA rounding (M3, 2026-11-03).** "Carbohydrate, by difference" can come out slightly
  below zero (raw chicken: −0.47 g); values between −1 and 0 are stored as 0. Foundation is
  pinned to the 2026-04-30 release, because the 2026-10-29 Foundation zip ships without
  `food.csv` and `food_nutrient.csv` (`scripts/fetch_usda.sh`).
- **How the Open Food Facts import keeps its promises (M3, 2026-11-03).**
  - A "flagged" product (energy 25–50% away from 4p + 4c + 9f) is stored with
    `quality = 'estimate'` instead of `'label'`, so search ranks it like other estimates.
  - "Missing from 3 consecutive imports" uses the import history in the `cron:off_import`
    job rows (their `result.release`): every imported row carries its import's start time
    in `source_version`.
  - A product found by the live lookup is saved through `nutrition.save_off_product`, an
    owner function that can only insert an Open Food Facts product and its barcode. The API
    itself still can't create shared foods (row-level security).
  - The first full run of the ~8 GB export is the staging cron (the owner approved the USDA
    downloads only); M3 proves the importer on fixtures.
- **What §8's ranking means in code (M3, 2026-11-03).**
  - "FNDDS when an equivalent lab food exists" is an FNDDS row whose head (the name before
    the first comma) matches a lab row in the same results.
  - A query "contains a brand" when one of its 1–3 word runs equals an imported brand,
    compared without case, accents or punctuation ("uncle bens" names "Uncle Ben's").
  - `word_similarity` scores every name containing the query at 1.0, so ties were decided by
    id. A name whose head is the query or its plural now comes first ("Apples, raw" for
    "apple"), then the score, then names starting with the query, generic rows before baby
    food and restaurant items, and shorter names (migration 0004). Measured on the real USDA
    import: p95 18 ms.
- **The inference service as built (M3 S5, 2026-11-03).**
  - Artifacts are TorchScript with their labels inside (`labels.json` as an extra file), so one
    file and one sha256 describe a version. The COCO detector is the exception: torchvision
    rebuilds it from its weights file (`metrics.format = "torchvision_detector"`), since a
    scripted detector returns a different shape.
  - A candidate is shadow-tested when its row carries `metrics.shadow_since`
    (`scripts/register_model.py --shadow`); the newest such candidate runs on 20% of photos.
  - One COCO pass per photo serves both the cutlery reference and the person check. No
    detector serving means "person unknown", and an unknown photo is never sent to the
    fallback, like one with a person (§5.6). On the weighed set the check found a foot at the
    edge of the fries photo: working as intended.
  - §3.3 step 7 compares the single region's box with the raw mask's box (specks included);
    against the processed mask it would always pass.
  - One scale is resolved per photo and shared by every region's portion.
  - The current model is registered with `temperature = 1.0` and `calibrated: false`:
    `inference/calibration.py` and `training/calibrate.py` are ready, but fitting T needs the
    Food-101 validation split (a Colab run).
- **`POST /recognitions` as built (M3 S6, 2026-11-03).**
  - A photo with a person in it, or one the person check couldn't run on, is never sent to the
    fallback: `skipped_reason: "person_in_photo"`, added to §5.5's list.
  - No Anthropic key configured is `skipped_reason: "unavailable"`, with no unit used.
  - A fallback item's portion is its `area_share` of its region's portion (or of the whole
    plate's), at the scale the inference service measured. Whole-plate mode replaces every
    region with Claude's items, so nothing is counted twice.
  - The system prompt is about 900 tokens. Whether it clears Haiku 5.5's minimum cacheable
    prefix is checked on the first live calls (`cache_read_input_tokens` in
    `ops.ai_usage_event`).
  - AI-5 (`scripts/eval_fallback.py`) is ready; it needs O11's 300 photos and an Anthropic key,
    so the fallback ships behind `LLM_FALLBACK_ENABLED` and AI-5 moves to M6 (prd/15 S5).
- **FNDDS uses nutrient numbers, not ids.** Its `food_nutrient.csv` writes 208 for energy where
  the other datasets write 1008; the importer translates through `nutrient.csv`, using whole
  numbers only (205.2, carbohydrate by summation, isn't 205).
- **Spec 12 Q1 (privacy):** resolved by D19 and §5.6.
- **Spec 12 Q2 (latency):** a 6-second cap, then the request continues without the
  fallback.
- **Spec 12 Q3 (triggers):** §3.5.

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why not let Claude recognise every photo? It's more accurate on unusual dishes."**
A: Cost, latency and dependence. Our model is free to run and answers in under a second
for most photos. Claude handles the minority it can't answer. A free plan with unlimited
photos is only affordable this way (R1, D17).

**Q: "Why does the fallback return search terms instead of nutrition numbers?"**
A: Every number the user sees must come from a source we can name: USDA or Open Food
Facts, scaled by the portion. A language model's guessed macros can't be traced or
reproduced (R2, D15).

**Q: "How do you know a confidence of 0.6 means anything?"**
A: Temperature scaling on the validation set makes the scores calibrated, and ECE ≤ 0.05
is a release gate (R9). Without that, a threshold is just a number someone picked.

**Q: "Why group the splits by capture session?"**
A: Photos of the same meal are near-duplicates. Splitting them across training and test
measures memory, not recognition. Grouped splits plus perceptual-hash deduplication give
an honest test score (§9.6).

**Q: "Isn't using Food-101 commercially a problem?"**
A: Its licence limits use to scientific fair use. We ship the current model while
building a dataset whose licences we control, and we record every source in a manifest.
The plan ends with retraining without Food-101 (§10.4).

## COMMON MISTAKES

- **Calling USDA or Open Food Facts at request time** "just for this one food" (R7).
- **Trusting Claude's `certainty` word as a probability** (R4).
- **Adding a `world_v1` class before its nutrition mapping exists** (§9.1).
- **Splitting the dataset image by image** (§9.6).
- **Shipping a model because its offline top-1 is higher**, without shadow agreement
  with what users actually saved (§10.3).
- **Forgetting to refund the quota unit when the fallback fails** (§5.5).
- **Sending a food photo with a person in it to the fallback** (§5.6).
- **Showing a cooking-method picker that changes nothing** (§4).
- **Loading the whole Open Food Facts export into memory** (§7.1).

# 04 — Portion Estimation & Depth Tiers

**Product:** `APPNAME` · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00` (D10, F13, F14, §11, §17 Q5), `03 §3`,
`05-portion-estimation.md` (GP2 pipeline), `13-portion-accuracy-backlog.md` (measured
baseline).

---

## WHY THIS FILE EXISTS

A calorie count is only as good as the gram count it multiplies. GP2 built a real 3-stage
monocular (single-camera) pipeline and measured it honestly: **18.2% average error,
coverage 66.7%, on 6 weighed photos**. The backlog then concluded that *"everything that
remains is blocked on photographs"*.

This file:
1. ends that block with a proper weighed test set;
2. finishes the monocular fixes against that set;
3. adds the depth tiers the owner asked for: LiDAR on iPhone Pro, ARCore Depth on
   Android, and the fixed monocular pipeline everywhere else, with a measured,
   agreed-in-advance claim before any marketing.

## WHAT PROBLEM IT SOLVES

- **A single camera can't see depth.** GP2's worst error (soup at 2.6× over) came from an
  assumed fill depth that a top-down photo can't measure (`13` §3).
- **Real-world scale is hard to find** without a reference object (3 of 5 photos had no
  plate scale, `13` §4).

A depth sensor measures both height and scale directly. Where there's no sensor, the fixed
monocular pipeline plus the user's portion slider keep the estimate honest.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| P1 | **Three tiers, chosen on the phone for each capture:** LiDAR → ARCore Depth → monocular (D10). | Every phone works, and the best available sensor is used. |
| P2 | **iOS LiDAR uses AVFoundation's `builtInLiDARDepthCamera` photo depth (up to 768×576, absolute), not ARKit (256×192).** Depth filtering is **off**. | Higher resolution, depth attached to the actual photo, and with filtering off, uncertain points are removed rather than invented (Apple's guidance for computer-vision use). |
| P3 | **Android uses ARCore's Depth API.** The app is "AR Optional": it installs on every phone, and ARCore is used only where it's supported. | The widest coverage on Android. Depth-from-motion works without a dedicated depth sensor. |
| P4 | **The phone captures, and the server computes.** The phone sends the photo, the depth map, a validity/confidence map and the camera intrinsics. All the geometry runs on the server. | Thin client (`02` A1): one tested implementation, improved without app releases. |
| P5 | **The output contract keeps GP2's range rule:** `{point_g, min_g, max_g, method, reference}` plus `depth_source` and `depth_quality`. A range is always returned, never a single number. | Honesty (`00 §3`). |
| P6 | **Every band is calibrated per method on the weighed set,** so that about **80%** of true weights fall inside it. | A range that doesn't contain the truth 8 times out of 10 is decoration. |
| P7 | **What users confirm on the slider is never used as ground truth.** It's anchored to our own estimate. Calibration uses weighed data only. Confirmations are for monitoring. | Anchoring bias: people nudge the number they're shown rather than estimate from scratch. |
| P8 | **A depth tier may be advertised only after it beats monocular** on the same weighed scenes by **≥ 30% lower error**, with absolute error ≤ 18% and band coverage ≥ 80% (§7). | Agreed in advance (`00 §11`). |
| P9 | **The monocular fixes from `13` are P0.** Depth is **P2**, scheduled once the owner has the test phones (`00 §17` Q5). | Most users have no depth sensor, so monocular quality matters most. |
| P10 | **No new trained model is required for depth.** It reuses the food segmenter and the container classifier. | Less to maintain. Every depth step is geometry that can be tested exactly. |

---

## 2. Output contract

```json
"portion": { "point_g": 182, "min_g": 151, "max_g": 214,
             "method": "depth_lidar",        // depth_lidar | depth_arcore | fused | reference_object | container_prior | shape_only
             "reference": "plate_plane",     // what set the scale: plate_plane | fork | credit_card | container_prior | frame_prior
             "depth_source": "lidar",        // lidar | arcore_depth | monocular
             "depth_quality": 0.83 }         // 0–1, null for monocular
```

- **Clamping** (kept from GP2's 2026-08-30 fix): the clamp protects the *point*, and the
  band is computed around the clamped point **without being clamped again**, so it always
  states the real uncertainty.
- **The slider** runs from `0.25 × min_g` to `2.5 × max_g` in 5 g steps (ounces for
  imperial users, `08`).

---

## 3. Capture: the native module `modules/depth-capture`

It's built with the Expo Modules API (`npx create-expo-module --local depth-capture`),
in Swift and Kotlin, with a config plugin that adds the permissions and manifest entries.
It requires an Expo development build (D2).

### 3.1 TypeScript interface

```ts
export type DepthSource = "lidar" | "arcore_depth" | "monocular";

export function getDepthCapabilities(): Promise<{
  lidar: boolean;              // iOS: builtInLiDARDepthCamera present
  arcoreDepth: "supported" | "needs_install" | "unsupported";   // Android: ARCore + DepthMode.AUTOMATIC
}>;

export const DepthCameraView: React.ComponentType<{
  mode: DepthSource;           // the screen chooses the best available tier
  onStatus: (s: { ready: boolean; depthReady: boolean; hint?: "move_slowly" | "hold_steady" | "too_close" | "too_far" }) => void;
  style?: ViewStyle;
}>;

export function capture(): Promise<{
  image: { uri: string; width: number; height: number };              // upright JPEG, long edge ≤ 1600 px
  depth?: { uri: string; width: number; height: number };             // uint16 little-endian, millimetres, 0 = invalid
  confidence?: { uri: string };                                       // uint8, same size as depth (0–255)
  intrinsics: { fx: number; fy: number; cx: number; cy: number; width: number; height: number }; // for `image`
  depthSource: DepthSource;
  tiltDeg: number;                                                    // from the device's motion sensor
  deviceModel: string;
}>;
```

**Orientation rule:** the module returns the image **and** the depth map in the same
upright orientation. It rotates the depth buffer by the same rotation as the photo, and
adjusts the intrinsics to match: for a 90° rotation it swaps `fx`/`fy` and `cx`/`cy` and
mirrors the principal point. If the image and the depth map are oriented differently,
every volume is wrong, and nothing on the server can detect it.

### 3.2 iOS: LiDAR tier

**Setting up the camera:**
1. Get the device: `AVCaptureDevice.default(.builtInLiDARDepthCamera, for: .video,
   position: .back)`. `nil` means no LiDAR, so use the monocular tier.
2. Choose a 4:3 format whose `supportedDepthDataFormats` includes
   `kCVPixelFormatType_DepthFloat32`, and the largest depth format (768×576 for photos).
3. Configure `AVCapturePhotoOutput` with `isDepthDataDeliveryEnabled = true`. For each
   capture, `AVCapturePhotoSettings` with `isDepthDataDeliveryEnabled = true` and
   **`isDepthDataFiltered = false`** (P2).

**Checks on the result:**
- `photo.depthData`, converted to `DepthFloat32`, must report
  `depthDataAccuracy == .absolute`. Relative depth is rejected and the capture falls back
  to monocular.
- **Intrinsics:** `depthData.cameraCalibrationData.intrinsicMatrix`, relative to
  `intrinsicMatrixReferenceDimensions`. The module scales them to the output JPEG's size.
  Lens distortion is ignored in v1, because the food sits near the centre of the frame.
  The weighed set shows whether it matters (§6).

**Encoding the depth map:**
- Depth in metres → `uint16` millimetres. NaN, ≤ 0 or > 3 m → 0, meaning invalid.
- The **confidence map** is 255 for valid pixels and 0 otherwise. With filtering off,
  AVFoundation leaves out low-confidence points instead of grading them.

**Preview and permissions:** an `AVCaptureVideoPreviewLayer` in the native view. Info.plist
needs `NSCameraUsageDescription`, which the config plugin adds.

### 3.3 Android: ARCore Depth tier

**Checking availability:**
- `ArCoreApk.getInstance().checkAvailability(context)`. If ARCore is
  `SUPPORTED_NOT_INSTALLED`, the screen offers "Enable depth (installs Google Play
  Services for AR)". Installation is requested **only if the user taps it**, and the app
  never forces it.
- Then create a session and check `session.isDepthModeSupported(Config.DepthMode.AUTOMATIC)`.

**Session configuration:**
- `Config.DepthMode.AUTOMATIC`, focus mode `AUTO`.
- Select the `CameraConfig` with the **largest CPU image size**, at least 1280×720,
  because recognition needs ≥ 640×480 and benefits from more.

**Capture:**
- Wait until the tracking state is `TRACKING` and `frame.acquireDepthImage16Bits()` stops
  throwing `NotYetAvailableException`.
- Depth from motion needs parallax, so the UI shows "move slowly left and right" with a
  progress ring until depth is ready. That's typically **1–3 seconds**.
- Then take, from the **same frame**:
  - `acquireCameraImage()` (YUV → JPEG);
  - `acquireDepthImage16Bits()` (dense, smoothed, millimetres);
  - `acquireRawDepthConfidenceImage()` (0–255).
- **Intrinsics:** `frame.getCamera().getImageIntrinsics()`, for the CPU image.

**Manifest** (added by the config plugin):
- `<meta-data android:name="com.google.ar.core" android:value="optional"/>`
- `<uses-feature android:name="android.hardware.camera.ar" android:required="false"/>`

**Preview:** a `GLSurfaceView` with ARCore's camera background renderer, following
Google's `hello_ar` sample. **This is the most native-heavy part of the whole project,
so budget for it (`15`).**

### 3.4 Monocular tier

- Uses `expo-camera` as it does today.
- **Guidance:** a near top-down angle (at most 20° from vertical, shown by a tilt
  indicator from the motion sensor), and "put a card or fork beside the plate for better
  accuracy" (the reference objects from `13` §1). The GP2 pipeline assumes top-down
  photos (`13` §3).

### 3.5 Capture guidance by tier

| Tier | Angle | Distance | Hint loop |
|---|---|---|---|
| LiDAR | 30–60° oblique works best: it sees both the plate surface and the height | 25–60 cm | `too_close` under 20 cm, `too_far` over 80 cm (from the centre depth) |
| ARCore | 30–60° oblique | 30–80 cm | `move_slowly` until depth is ready, then `hold_steady` |
| Monocular | ≤ 20° from top-down | Whole plate in frame | Tilt indicator |

**Shutter:** the shutter button unlocks once `depthReady` is true. On the LiDAR tier
that's immediate. A capture taken with the depth tier but without valid depth is sent as
monocular. **It never fails.**

---

## 4. Server: volume from depth (`backend/inference/portion/depth/`)

**Input:**
- the decoded depth map `D` (metres, 0 = invalid) and confidence map `C`;
- the intrinsics scaled to the depth resolution (`fx_d = fx · W_d / W_img`, and so on);
- the food mask and per-item masks from `03 §3.3`, resized to the depth resolution
  (nearest neighbour);
- the container mask and the container class (plate or bowl) from the existing container
  model.

**1. Check the payload.**
- The depth size must match `capture.depth_size`, with an aspect ratio within 2% of the
  image's.
- Valid pixels inside the food mask must make up ≥ **60%** of it.
- Median food depth must be between 0.15 and 1.2 m.

Any failure → `depth_ignored` (`02 §5.5`), and the request continues as monocular.

**2. Back-project.** Every valid pixel `(u, v)` with `C ≥ 128` becomes a 3D point:
`Z = D(u, v)`, `X = (u − cx_d) · Z / fx_d`, `Y = (v − cy_d) · Z / fy_d`.

**3. Find the support plane with RANSAC.**
- **Candidate points:** a ring around the food (the food mask dilated by 40 px minus the
  mask dilated by 12 px, at depth resolution), limited to the container mask when there
  is a plate. That ring is the plate surface, or the table for food served without a
  plate.
- **RANSAC:** 200 iterations, a 4 mm inlier threshold, then refit the plane on the
  inliers with least squares.
- **Accept** the plane only if inliers are ≥ 50% of the ring and the plane's normal is
  within 70° of the camera's viewing direction. Otherwise → `depth_ignored`.

**4. Height map on a 2 mm grid.**
- Project the food points onto the plane, and take each point's signed height `h` above
  it, toward the camera.
- Keep `0 < h ≤ 15 cm`.
- Bin the points into a 2 mm × 2 mm grid on the plane. Each cell takes the **maximum**
  `h`: the top surface is what we see, and food has no visible overhangs.
- **Fill holes** inside the mask's footprint with a 5×5 median, but only if the holes
  cover less than 20% of the footprint. Beyond that, `depth_quality` drops (step 7).

**5. Volume.** `V = Σ cell_area × h_cell`, over the cells inside each item's footprint
(per-item masks projected onto the plane). For fallback items without their own mask,
the region's volume is split by `area_share` (`03 §5.4`).

**6. Bowls** (container class `bowl`, or `bowl_like` detected geometrically when the
container points rise ≥ 2 cm above the support plane in a ring):
- **The rim:** the highest 10% of container points form a ring. Fit a circle to them on
  the rim plane to get the rim radius `R`.
- **The surface:** the plane of the food or liquid surface (RANSAC over the food points
  when they're flat, which handles soups and cereals), at depth `s` below the rim plane.
- **The bowl's depth `D_b`:** measured when the inner wall is visible down to a
  "floor" (valid points of the container below the food surface). Otherwise use the
  prior `D_b = k_bowl · 2R`, with `k_bowl` from `container_priors.py`, refit on the
  weighed bowls.
- **Liquid volume** (the bowl modelled as a spherical cap, with sphere radius
  `ρ = (R² + D_b²) / (2·D_b)` and fill height from the bottom `h = D_b − s`):
  `V = π·h²·(3ρ − h)/3`.
- **Food heaped above the rim** adds the height-map volume of the part above the rim
  plane.
- **This replaces the assumed `LIQUID_IN_BOWL` fill depth for depth captures.** That
  assumption caused GP2's worst error (`13` §3).

**7. Depth quality score:**
`depth_quality = 0.4·valid_share + 0.3·plane_inlier_ratio + 0.2·(1 − hole_share) + 0.1·tilt_ok`,
each term between 0 and 1, where `tilt_ok` = 1 when the angle is within the guidance
range for the tier.

**8. Mass.**
- `mass = V × density`.
- Density comes from the label (the existing `densities.py` table, moved to the inference
  service), **or** from the resolved food's `food_group` default (a new density-by-group
  table, `food_group` on `nutrition.food`, `01 §5.1`) for `llm/*` labels.
- The density's uncertainty range goes into the band (step 10).

**9. Combining with monocular** (in log space, because mass errors are multiplicative):

| `depth_quality` | Method used |
|---|---|
| ≥ 0.70 | **Depth only.** `method = depth_lidar` or `depth_arcore`. |
| 0.40–0.70 | **Fused:** `log m = (w_d·log m_d + w_m·log m_m)/(w_d + w_m)`, with `w = 1/σ²` and `σ` = the calibrated log-error of each method (§6.4). `method = fused`. |
| < 0.40 | **Monocular**, plus `depth_ignored`. |

**10. The band:** `[point·(1 − ε_lo), point·(1 + ε_hi)]`. `ε` comes from **this method's
calibration table** (§6.4), widened by the density's uncertainty:
`ε_total = sqrt(ε_method² + ε_density²)`.

**Performance budget:** ≤ **300 ms** p95 for steps 1–10. Everything is vectorised NumPy and
OpenCV, with RANSAC on at most 20,000 sampled ring points. **No Open3D dependency** (one
less large native library on the server).

---

## 5. Monocular fixes (P0, in `13`'s order of measured impact)

Every change is judged by the regression gate (`scripts/eval_portion_mape.py`) **on the new
300-photo set (§6)**, run before **and** after the change.

| # | Item (`13` §) | What ships | Done when |
|---|---|---|---|
| M1 | Credit-card reference detector (§1) | `reference_detector.py` gains a `credit_card` path: 85.60 mm, ISO/IEC 7810 ID-1. The prototype is `scripts/card_reference_prototype.py`, and `scripts/card_fp_audit.py` checks false positives. | Card photos on the set average ≤ 10% error. False positives are 0 on the 300-photo set. |
| M2 | Dead reference entries (§2) | Delete `coin`, `smartphone`, `chopsticks` and `hand` from `reference_sizes.py`, or mark them `unimplemented` | The table lists only references that can actually fire |
| M3 | Rim detection using the segmenter (§4) | Train a **container** class into the segmenter (food / container / background), using the labelled crockery set from `13` §0, which is now part of §6 | Container scale is found on ≥ 75% of plated photos in the set |
| M4 | Bowl/plate classifier (§5) | Retrain on the labelled container set, then calibrate | Bowl/plate accuracy ≥ 95% on the set, ECE ≤ 0.05 |
| M5 | `LIQUID_IN_BOWL` fill depth (§3) | Refit the fill-depth prior on the weighed bowls. Show "how full is the bowl?" as a 3-step chip (¼, ½, ¾) whenever the method is monocular and the class is a liquid. | Soup average error ≤ 25% on the set |
| M6 | `shape_only` frame width (§6) | Refit once the set has ≥ 10 `shape_only` rows (the evidence `13` asked for) | The refit is backed by ≥ 10 rows and lowers the `shape_only` error |
| M7 | Salads (F14) | Weigh at least 5 salads first. If they confirm the over-read, move them from `IRREGULAR_PILE k=0.5` to a fitted `FLAT_DISC h` (the same remedy as fries) | Salad average error ≤ 30% |

**Monocular P0 target on the whole set:** average error **≤ 25%**, band coverage
**≥ 75%**, and an estimate for **every** photo (coverage, in the GP2 sense of the scale
being found, is reported separately).

---

## 6. The weighed test set (ends the "blocked on photographs" state)

### 6.1 Protocol (in-house, `03 §9.2`)

- **60 dishes:**
  - **40% plated:** rice, pasta, meat, vegetables, fries, salads;
  - **30% in bowls:** soups, cereal, salads, stews;
  - **30% mixed plates.**
- **Per dish, record:**
  - the kitchen-scale weight, plate empty and full (1 g precision);
  - the label;
  - the container type and diameter (tape measure);
  - with or without cutlery or a card (roughly half each).
- **Captures per dish:**
  - **LiDAR iPhone:** 2 (one oblique at 45°, one near top-down);
  - **ARCore Android:** 2 (same angles);
  - **monocular:** 1 top-down.
- **Total:** 60 × 5 = **300 captures**, all of the same real portions, so the tiers can be
  compared directly.
- **Storage:** an `ml.training_sample` row per capture (`source = 'in_house'`,
  `weighed_g`, `depth_object_key`, `depth_source`, `split = 'test'`, frozen as
  `portion-test-v1`).
- **Before the test phones arrive** (`00 §17` Q5), the monocular captures are collected
  first, and the depth captures are re-shot for the same dishes later.

### 6.2 Development data, kept apart from the test set

- **Nutrition5k overhead RGB-D:** used to develop the depth algorithm's plane, height-map
  and volume steps. Its licence is recorded as in `03 §9.5`.
- **Own development captures:** a separate set of about 100, used for tuning.
- **Thresholds (§4) are tuned only on these, never on `portion-test-v1`.**

### 6.3 Harness

`scripts/eval_portion_mape.py` gains:
- `--tier {lidar,arcore_depth,monocular,all}`;
- reading depth from storage;
- per-tier and per-method tables.

**Output:** average error, median error, bias (mean signed error), band coverage, and the
share of photos with an estimate. It's written to `training/reports/portion/<date>.md`.
**A regression of more than 2 points of average error on any tier fails CI** for any
change under `inference/portion/` (a small fixed subset runs in CI, the full set
nightly).

### 6.4 Calibrating the bands (P6)

- For each method, collect `r = log(true / point)` over the development split, and set
  `ε_lo` and `ε_hi` from the 10th and 90th percentiles of `r`.
- `σ` (for fusion) is the standard deviation of `r`.
- The results are stored as a versioned table, `inference/portion/calibration_v1.json`.
- **The test set checks the result:** coverage must land at 80% ± 7 points, otherwise
  recalibrate on more development data.

---

## 7. Gates for advertising depth (P8)

For each depth tier, on the **same scenes** of `portion-test-v1`:

| Metric | Gate |
|---|---|
| Average error vs monocular on the same dishes | **≤ 0.70 ×** the monocular error (≥ 30% better) |
| Absolute average error | **≤ 18%** |
| Band coverage | **≥ 80%** (± 7) |
| Share of depth captures that stayed depth (not `depth_ignored`) | **≥ 85%** |

**While the gates are being measured,** the tier can run with "depth-assisted" wording and
no accuracy claim. **Once they pass,** the app may say "LiDAR-enhanced accuracy" or
"Depth-enhanced accuracy" (Android), and the claim's evidence report is linked from `13`.
**If a tier fails,** it runs in shadow mode: depth is computed and logged, but the
monocular estimate is shown. `features.depth_lidar` and `features.depth_arcore` control
this from `/meta/config` (`02 §5.1`).

---

## 8. The portion slider and monitoring

- **The user confirms or adjusts on the slider** (as in GP2 FR06). The saved value
  becomes `meal_item.quantity_g` and `ml.recognition_event.confirmed_g`.
- **Monitoring only** (P7): the median of `confirmed_g / point_g` by label and by tier, and
  the share of meals where the user moved the slider more than 25%. A label whose median
  ratio drifts outside 0.8–1.25 for 2 weeks is flagged **for weighing**, never
  auto-corrected.
- **Monocular, liquid class:** the fill chip from M5 appears **before** the slider, because
  it's the biggest single source of error.

---

## 9. Code layout and configuration

```
mobile/modules/depth-capture/
  index.ts · src/DepthCaptureModule.ts · src/DepthCameraView.tsx
  ios/DepthCaptureModule.swift · ios/LiDARCapture.swift · ios/DepthEncoding.swift
  android/src/main/java/.../DepthCaptureModule.kt · ArCoreCapture.kt · BackgroundRenderer.kt · DepthEncoding.kt
  plugin/withDepthCapture.ts          # Info.plist + AndroidManifest entries (P3)
backend/inference/portion/
  pipeline.py                          # entry: monocular + depth + fusion → contract (§2)
  monocular/ (moved from app/ml/portion: container_model, container_priors, densities, reference_detector, reference_sizes, segmenter, shape_priors)
  depth/ align.py · plane.py · heightmap.py · bowl.py · volume.py · quality.py · fuse.py
  calibration_v1.json · density_by_group.json
backend/scripts/eval_portion_mape.py (extended)
```

| Config key | Default |
|---|---|
| `DEPTH_MIN_VALID_SHARE` | 0.60 |
| `DEPTH_PLANE_INLIER_MM` | 4 |
| `DEPTH_PLANE_MIN_INLIER_RATIO` | 0.50 |
| `DEPTH_GRID_MM` | 2 |
| `DEPTH_MAX_HEIGHT_CM` | 15 |
| `DEPTH_QUALITY_DEPTH_ONLY` | 0.70 |
| `DEPTH_QUALITY_FUSED_MIN` | 0.40 |
| `DEPTH_ARCORE_SOURCE` | `smoothed` (or `raw`, chosen on the development set) |

---

## 10. Tests

- **Synthetic geometry (unit, exact):**
  - generate a plane at a known pose, plus a box, cylinder or spherical cap of known
    volume;
  - render a depth map with known intrinsics;
  - the computed volume must be within 2% for clean depth;
  - with ±3 mm Gaussian noise, 10% invalid pixels and a 30° tilt, within 8%.
- **The orientation test:** the same synthetic scene rotated 90°, 180° and 270° through
  the module's encoding gives the same volume. This catches the orientation bug in §3.1.
- **Bowls:** synthetic bowls (spherical caps of known `R` and `D_b`) at fill levels of 25%,
  50% and 75%; the liquid volume must be within 5%.
- **Clamp and band:** GP2's tests are kept (`test_m4_portion.py`,
  `test_m4_container_model.py`), plus property tests that `min_g ≤ point_g ≤ max_g` always
  holds and the band never collapses at a clamp.
- **Regression gate:** §6.3.
- **On a device (manual, scripted in `14 §7`):** capability detection on 4 phones (a
  LiDAR iPhone, a non-LiDAR iPhone, an ARCore Android, a non-ARCore Android), plus
  ARCore's install prompt, `depth_ignored` falling back to monocular, and offline capture
  queueing the photo for later recognition.

---

## Resolved questions

- **`00 §17` Q5 (test phones):** depth is P2, after the phones arrive. Monocular and the
  set's monocular captures go ahead now.

## DISCUSSION / DEFENSE QUESTIONS

**Q: "LiDAR is accurate to centimetres in a room. Is that good enough for a plate of rice?"**
A: The LiDAR depth camera fuses sparse LiDAR points with the colour image into a dense
768×576 map, which is most reliable for the plate surface and the food's height. A pile
2–4 cm tall is within reach, and the weighed set decides, not the spec sheet. That's why
the claim has a gate agreed in advance (§7).

**Q: "Why compute on the server instead of the phone?"**
A: One implementation, tested against synthetic geometry and the weighed set, and
improvable without an app release. The phone only captures. Sending the data costs about
100 KB per photo (P4).

**Q: "Why not learn the correction from users' slider changes? You have millions of
them."**
A: Because they're anchored: people adjust the number we show them instead of estimating
independently. Learning from that would train the model to agree with itself. Only
weighed data trains or calibrates the estimate (P7).

**Q: "Why a spherical-cap bowl model?"**
A: Bowls come in many shapes, but we can measure the rim radius and the surface depth
directly. The spherical cap is the simplest shape that is exact for round bowls and
reasonable for most others. Its shape factor `k_bowl` is fitted on the weighed bowls,
and the band accounts for the remaining uncertainty.

## COMMON MISTAKES

- **Rotating the photo but not the depth map,** or not adjusting the intrinsics (§3.1).
- **Using filtered depth** for measurement (P2).
- **Fitting the plane on the table when the food is on a plate with a raised rim.** Use
  the ring inside the container mask (§4 step 3).
- **Summing height × pixel area in image space.** Pixel footprints change with depth and
  tilt. Integrate on the plane grid (§4 steps 4–5).
- **Tuning thresholds on the test set** (§6.2).
- **Clamping the band together with the point** (§2, the GP2 lesson).
- **Treating slider confirmations as ground truth** (P7).
- **Forcing the ARCore install** (§3.3).
- **Claiming depth accuracy before the §7 gates pass.**

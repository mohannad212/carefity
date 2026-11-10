// The live capture checks (prd/07 §4.2, B5), on one frame of landmarks.
//
// The same rules, in the same order, as the server's `app/body/checkins/pose.py`: the phone
// guides at tolerance 1.0, the server repeats them at 1.2, and both read the shared vectors
// in `backend/tests/vectors/pose_frames_v1.json`. Pure functions: the native module only
// supplies the frames (landmarks, the device's tilt and the light it measured).

/** x and y normalised to the frame (0-1), and MediaPipe's visibility (0-1). */
export type Landmark = readonly [x: number, y: number, visibility: number];
export type Pose = readonly Landmark[];
export type View = 'front' | 'side' | 'back';

export type Frame = {
  poses: readonly Pose[];
  width: number;
  height: number;
  pitchDeg?: number;
  rollDeg?: number;
  /** Mean luminance (0-255) of the person's box and of everything around it. */
  light?: { person: number; background: number };
};

export type Reason =
  | 'no_person' | 'multiple_people' | 'pose_invalid' | 'too_tilted' | 'too_dark';
export type Check =
  | 'one_person' | 'whole_body' | 'step_closer' | 'step_back' | 'phone_upright'
  | 'face_camera' | 'turn_around' | 'shoulders_level' | 'arms_away' | 'feet_hip_width'
  | 'turn_to_side' | 'arms_forward' | 'light' | 'backlit';
export type Verdict = { reason: Reason; check: Check } | null;

export const NOSE = 0;
const L_SH = 11, R_SH = 12, L_WR = 15, R_WR = 16, L_HIP = 23, R_HIP = 24;
const L_KNEE = 25, R_KNEE = 26, L_ANK = 27, R_ANK = 28;
export const BODY = [L_SH, R_SH, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANK, R_ANK] as const;
const PAIRS = [[L_SH, R_SH], [L_HIP, R_HIP], [L_KNEE, R_KNEE], [L_ANK, R_ANK]] as const;

export const LIMITS = {
  visible: 0.6,
  margin: 0.03,
  height: [0.60, 0.85],
  heightCap: 0.97,
  tiltDeg: 3.0,
  shoulderLevelDeg: 5.0,
  armDeg: [15.0, 35.0],
  feetHipRatio: [0.6, 1.8],
  sideOverlap: 0.15,
  noseHidden: 0.5,
  light: [80.0, 200.0],
  backlight: 40.0,
} as const;

const degrees = (radians: number) => (radians * 180) / Math.PI;
const px = (f: Frame, p: Landmark): [number, number] => [p[0] * f.width, p[1] * f.height];

function armAngle(f: Frame, pose: Pose, shoulder: number, wrist: number, hip: number): number {
  const [sx, sy] = px(f, pose[shoulder]!);
  const [wx, wy] = px(f, pose[wrist]!);
  const [hx, hy] = px(f, pose[hip]!);
  return Math.abs(degrees(Math.atan2(wx - sx, wy - sy) - Math.atan2(hx - sx, hy - sy)));
}

function wholeBody(pose: Pose, view: View, t: number): boolean {
  const visible = LIMITS.visible / t;
  const margin = LIMITS.margin / t;
  const points: Landmark[] = view === 'side'
    // the nearer of each pair; on a tie the left one, like Python's max()
    ? PAIRS.map(([a, b]) => (pose[b]![2] > pose[a]![2] ? pose[b]! : pose[a]!))
    : BODY.map((i) => pose[i]!);
  if (view !== 'back') points.push(pose[NOSE]!);
  return points.every(([x, y, v]) =>
    v >= visible && margin <= x && x <= 1 - margin && margin <= y && y <= 1 - margin);
}

function distance(pose: Pose, t: number): Check | null {
  const lo = LIMITS.height[0] / t;
  const hi = Math.min(LIMITS.height[1] * t, LIMITS.heightCap);
  const height = Math.max(pose[L_ANK]![1], pose[R_ANK]![1]) - pose[NOSE]![1];
  if (height < lo) return 'step_closer';
  if (height > hi) return 'step_back';
  return null;
}

export function tilted(f: Frame, t = 1.0): boolean {
  const limit = LIMITS.tiltDeg * t;
  return [f.pitchDeg, f.rollDeg].some((v) => typeof v === 'number' && Math.abs(v) > limit);
}

function frontRules(f: Frame, pose: Pose, t: number): Check | null {
  const [lx, ly] = px(f, pose[L_SH]!);
  const [rx, ry] = px(f, pose[R_SH]!);
  if (degrees(Math.atan2(Math.abs(ly - ry), Math.abs(lx - rx))) > LIMITS.shoulderLevelDeg * t) {
    return 'shoulders_level';
  }
  const lo = LIMITS.armDeg[0] / t;
  const hi = LIMITS.armDeg[1] * t;
  for (const [shoulder, wrist, hip] of [[L_SH, L_WR, L_HIP], [R_SH, R_WR, R_HIP]] as const) {
    const angle = armAngle(f, pose, shoulder, wrist, hip);
    if (!(lo <= angle && angle <= hi)) return 'arms_away';
  }
  const hips = Math.abs(px(f, pose[L_HIP]!)[0] - px(f, pose[R_HIP]!)[0]);
  const feet = Math.abs(px(f, pose[L_ANK]!)[0] - px(f, pose[R_ANK]!)[0]);
  const ratio = hips > 0 ? feet / hips : Number.NaN;
  if (!(LIMITS.feetHipRatio[0] / t <= ratio && ratio <= LIMITS.feetHipRatio[1] * t)) {
    return 'feet_hip_width';
  }
  return null;
}

function sideRules(f: Frame, pose: Pose, t: number): Check | null {
  const shouldersY = (pose[L_SH]![1] + pose[R_SH]![1]) / 2;
  const hipsY = (pose[L_HIP]![1] + pose[R_HIP]![1]) / 2;
  const torso = (hipsY - shouldersY) * f.height;
  const apart = Math.abs(pose[L_SH]![0] - pose[R_SH]![0]) * f.width;
  if (torso <= 0 || apart > LIMITS.sideOverlap * t * torso) return 'turn_to_side';
  const midShoulder = (pose[L_SH]![0] + pose[R_SH]![0]) / 2;
  const facing = pose[NOSE]![0] >= midShoulder ? 1 : -1;
  const wrists = (pose[L_WR]![0] + pose[R_WR]![0]) / 2;
  const hips = (pose[L_HIP]![0] + pose[R_HIP]![0]) / 2;
  if ((wrists - hips) * facing < 0) return 'arms_forward';
  return null;
}

/** The first failed rule, in the server's order, or null when the frame can be taken. */
export function evaluate(f: Frame, view: View, t = 1.0): Verdict {
  if (f.poses.length === 0) return { reason: 'no_person', check: 'one_person' };
  if (f.poses.length > 1) return { reason: 'multiple_people', check: 'one_person' };
  const pose = f.poses[0]!;
  if (!wholeBody(pose, view, t)) return { reason: 'pose_invalid', check: 'whole_body' };
  const far = distance(pose, t);
  if (far) return { reason: 'pose_invalid', check: far };
  if (tilted(f, t)) return { reason: 'too_tilted', check: 'phone_upright' };
  let hint: Check | null;
  if (view === 'side') {
    hint = sideRules(f, pose, t);
  } else {
    if (view === 'front' && pose[NOSE]![2] < LIMITS.visible / t) {
      return { reason: 'pose_invalid', check: 'face_camera' };
    }
    if (view === 'back' && pose[NOSE]![2] >= LIMITS.noseHidden) {
      return { reason: 'pose_invalid', check: 'turn_around' };
    }
    hint = frontRules(f, pose, t);
  }
  if (hint) return { reason: 'pose_invalid', check: hint };
  if (f.light) {
    const { person, background } = f.light;
    if (!(LIMITS.light[0] / t <= person && person <= Math.min(LIMITS.light[1] * t, 255))) {
      return { reason: 'too_dark', check: 'light' };
    }
    if (background - person > LIMITS.backlight * t) return { reason: 'too_dark', check: 'backlit' };
  }
  return null;
}

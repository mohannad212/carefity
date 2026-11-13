import fs from 'node:fs';
import path from 'node:path';

import en from '@/i18n/en.json';
import {
  type Analysis, BEEPS, type Check, type Frame, type Landmark, TIMER_S, TIMER_SHORT_S, type View,
  checkShot, evaluate, outline, remaining, startTimer, tick,
} from '@/features/progress/capture';

// The guided pose for each view, from the shared vectors.
type Case = { name: string; view: View; poses: Landmark[][] };
const vectors = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../../../../backend/tests/vectors/pose_frames_v1.json'), 'utf8'),
) as { frame: { width: number; height: number }; cases: Case[] };
const guided = (view: View): Landmark[] =>
  vectors.cases.find((c) => c.name === `${view}, the guided pose`)!.poses[0]!;

const LIGHT = { person: 130, background: 130 };
const W = vectors.frame.width;
const H = vectors.frame.height;
const good = (view: View = 'front', shift = 0): Frame => ({
  poses: [guided(view).map(([x, y, v]) => [x + shift, y, v] as const)], width: W, height: H,
  light: LIGHT,
});
const nobody: Frame = { poses: [], width: W, height: H, light: LIGHT };

/** Tick a timer every 100 ms from t = 0 to `until` ms; every event with its time. */
function runTimer(seconds: number, until: number) {
  let timer = startTimer(seconds, 0);
  const events: { at: number; type: string; remaining?: number }[] = [];
  for (let now = 0; now <= until; now += 100) {
    const out = tick(timer, now);
    timer = out.timer;
    out.events.forEach((e) => events.push({ at: now, ...e }));
  }
  return { timer, events };
}

describe('the self-timer', () => {
  it('10 s by default: a beep at 3, 2 and 1 seconds left, then one shot', () => {
    expect(TIMER_S).toBe(10);
    const { timer, events } = runTimer(TIMER_S, 15_000);
    expect(events).toEqual([
      { at: 7000, type: 'beep', remaining: 3 },
      { at: 8000, type: 'beep', remaining: 2 },
      { at: 9000, type: 'beep', remaining: 1 },
      { at: 10_000, type: 'shoot' },
    ]);
    expect(timer.done).toBe(true);
  });

  it('3 s: beeps straight away, then shoots once', () => {
    const { events } = runTimer(TIMER_SHORT_S, 6000);
    expect(events.map((e) => [e.at, e.type])).toEqual([
      [0, 'beep'], [1000, 'beep'], [2000, 'beep'], [3000, 'shoot'],
    ]);
  });

  it('a late tick catches up: every beep once, and still one shot', () => {
    const late = tick(startTimer(TIMER_S, 0), 12_000);
    expect(late.events).toEqual([
      { type: 'beep', remaining: 3 }, { type: 'beep', remaining: 2 }, { type: 'beep', remaining: 1 },
      { type: 'shoot' },
    ]);
    expect(tick(late.timer, 13_000).events).toEqual([]);
  });

  it('shows whole seconds left, rounded up', () => {
    const timer = startTimer(TIMER_S, 1000);
    expect(remaining(timer, 1000)).toBe(10);
    expect(remaining(timer, 1001)).toBe(10);
    expect(remaining(timer, 2000)).toBe(9);
    expect(remaining(timer, 20_000)).toBe(0);
  });

  it('a timer that is dropped (cancelled) never fires: nothing is due before its time', () => {
    const { events } = runTimer(TIMER_S, 6900); // cancelled at 6.9 s
    expect(events).toEqual([]);
    expect(BEEPS).toBe(3);
  });
});

const shot = (view: View = 'front'): Analysis => good(view);
const upright = { pitchDeg: 0.5, rollDeg: -0.5 };
const feetCut = (): Analysis => ({
  ...good(), poses: [guided('front').map(([x, y, v], i) => [x, i === 27 || i === 28 ? 0.99 : y, v] as const)],
});

describe('the instant check (prd/07 §4.2)', () => {
  it('a good photo passes, for every view', () => {
    for (const view of ['front', 'side', 'back'] as const) {
      expect(checkShot(shot(view), upright, view)).toBeNull();
    }
  });

  it('a tilted phone is reported before whole-body and distance, on the phone only', () => {
    const tilted = { pitchDeg: -19, rollDeg: -1 };
    expect(checkShot(feetCut(), tilted, 'front')).toEqual({ reason: 'too_tilted', check: 'phone_upright' });
    // the server's order (evaluate) reports the cut-off feet first
    expect(evaluate({ ...feetCut(), ...tilted }, 'front')).toEqual({ reason: 'pose_invalid', check: 'whole_body' });
    // upright, the same photo gets the whole-body hint
    expect(checkShot(feetCut(), upright, 'front')).toEqual({ reason: 'pose_invalid', check: 'whole_body' });
  });

  it('uses the tilt recorded with the shot, not one in the analysis', () => {
    const analysed: Analysis = { ...good(), pitchDeg: 30 }; // a later reading, ignored
    expect(checkShot(analysed, upright, 'front')).toBeNull();
    expect(checkShot(good(), { pitchDeg: 4 }, 'front')).toEqual({ reason: 'too_tilted', check: 'phone_upright' });
  });

  it('nobody, two people, or a failed analysis: the one-person hint, even when tilted', () => {
    const tilted = { pitchDeg: 10 };
    expect(checkShot(nobody, tilted, 'front')).toEqual({ reason: 'no_person', check: 'one_person' });
    expect(checkShot({ ...good(), poses: [good().poses[0]!, good().poses[0]!] }, upright, 'front'))
      .toEqual({ reason: 'multiple_people', check: 'one_person' });
    expect(checkShot({ ...good(), error: 'decode failed' }, upright, 'front'))
      .toEqual({ reason: 'no_person', check: 'one_person' });
  });

  it('the wrong view fails with that view\'s hint', () => {
    expect(checkShot(shot('front'), upright, 'back')).toEqual({ reason: 'pose_invalid', check: 'turn_around' });
  });

  it('light comes from the photo', () => {
    expect(checkShot({ ...good(), light: { person: 40, background: 40 } }, upright, 'front'))
      .toEqual({ reason: 'too_dark', check: 'light' });
  });
});

// A small seeded PRNG, so the property run is the same every time.
function prng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe('the instant check never passes a photo the server order fails (a property, FR-B3)', () => {
  it('over 2000 random photos and tilts, checkShot passes exactly when evaluate passes', () => {
    const rand = prng(20261110);
    const variants: (() => Analysis)[] = [
      () => good('front', (rand() - 0.5) * 0.02),
      () => nobody,
      () => ({ ...good(), poses: [good().poses[0]!, good().poses[0]!] }),
      () => feetCut(),
      () => ({ ...good(), light: { person: 30 + rand() * 200, background: 30 + rand() * 200 } }),
      () => ({ ...good(), poses: [guided('front').map(([x, y, v], i) => [x, y, i === 27 ? rand() : v] as const)] }),
      () => ({ ...good(), poses: [guided('front').map(([x, y, v]) => [x, 0.25 + (y - 0.25) * (0.5 + rand()), v] as const)] }),
    ];
    let passes = 0;
    let fails = 0;
    for (let i = 0; i < 2000; i += 1) {
      const photo = variants[Math.floor(rand() * variants.length)]!();
      const tilt = { pitchDeg: (rand() - 0.5) * 12, rollDeg: (rand() - 0.5) * 12 };
      const phone = checkShot(photo, tilt, 'front');
      const server = evaluate({ ...photo, ...tilt }, 'front');
      expect(phone === null).toBe(server === null);
      if (phone === null) passes += 1; else fails += 1;
    }
    expect(passes).toBeGreaterThan(50); // both sides exercised, not vacuous
    expect(fails).toBeGreaterThan(50);
  });
});

describe('the hints and the ghost', () => {
  it('every check has a hint in plain language', () => {
    const checks: Check[] = ['one_person', 'whole_body', 'step_closer', 'step_back',
      'phone_upright', 'face_camera', 'turn_around', 'shoulders_level', 'arms_away',
      'feet_hip_width', 'turn_to_side', 'arms_forward', 'light', 'backlit'];
    for (const check of checks) expect(en.capture.hint[check]).toMatch(/^[A-Z]/);
  });

  it('the ghost is the previous outline in preview pixels, without hidden limbs', () => {
    const pose = guided('front');
    const segments = outline(pose, 300, 400);
    expect(segments).toHaveLength(18);
    expect(segments[0]).toEqual({ x1: pose[11]![0] * 300, y1: pose[11]![1] * 400,
                                  x2: pose[12]![0] * 300, y2: pose[12]![1] * 400 });
    const hiddenArm = pose.map(([x, y, v], i) => [x, y, i === 15 ? 0.1 : v] as const);
    expect(outline(hiddenArm, 300, 400)).toHaveLength(17);
    expect(outline(null, 300, 400)).toEqual([]);
  });
});

describe(`the light checks (the phone measures light itself, so they aren't in the vectors)`, () => {
  const lit = (person: number, background: number): Frame => ({ ...good(), light: { person, background } });
  it(`too dark, too bright and backlit, at the phone's limits`, () => {
    expect(evaluate(lit(130, 130), 'front')).toBeNull();
    expect(evaluate(lit(79, 79), 'front')).toEqual({ reason: 'too_dark', check: 'light' });
    expect(evaluate(lit(80, 80), 'front')).toBeNull();
    expect(evaluate(lit(201, 201), 'front')).toEqual({ reason: 'too_dark', check: 'light' });
    expect(evaluate(lit(120, 161), 'front')).toEqual({ reason: 'too_dark', check: 'backlit' });
    expect(evaluate(lit(120, 160), 'front')).toBeNull();
  });
  it(`the server's 1.2 tolerance loosens them like pose.py`, () => {
    expect(evaluate(lit(70, 70), 'front', 1.2)).toBeNull(); // 80 / 1.2 = 66.7
    expect(evaluate(lit(60, 60), 'front', 1.2)).toEqual({ reason: 'too_dark', check: 'light' });
    expect(evaluate(lit(120, 167), 'front', 1.2)).toBeNull(); // 40 × 1.2 = 48
  });
  it('a frame without light statistics is judged on the pose alone', () => {
    expect(evaluate({ ...good(), light: undefined }, 'front')).toBeNull();
  });
});

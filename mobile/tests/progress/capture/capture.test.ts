import fs from 'node:fs';
import path from 'node:path';

import en from '@/i18n/en.json';
import {
  COUNTDOWN_S, type CaptureEvent, type CaptureState, type Check, type Frame, type Landmark,
  STEADY_MS, type View, evaluate, initial, outline, shutter, step,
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

/** Feed `frames` at 10 fps from t = 0; every event with its time. */
function run(frames: Frame[], view: View = 'front', start: CaptureState = initial()) {
  let state = start;
  const events: { at: number; event: CaptureEvent }[] = [];
  frames.forEach((frame, i) => {
    const out = step(state, frame, view, i * 100);
    state = out.state;
    out.events.forEach((event) => events.push({ at: i * 100, event }));
  });
  return { state, events };
}

const repeat = (frame: Frame, n: number) => Array.from({ length: n }, () => frame);

describe('the guided capture', () => {
  it('waits for 1.5 s of stillness, counts down 3 s with a beep a second, takes one photo', () => {
    const { state, events } = run(repeat(good(), 60));
    expect(events.map((e) => [e.at, e.event])).toEqual([
      [STEADY_MS, { type: 'beep', remaining: 3 }],
      [STEADY_MS + 1000, { type: 'beep', remaining: 2 }],
      [STEADY_MS + 2000, { type: 'beep', remaining: 1 }],
      [STEADY_MS + COUNTDOWN_S * 1000, { type: 'capture', manual: false }],
    ]);
    expect(state.phase).toBe('captured');
  });

  it('shows the first failing check and never counts down while one fails', () => {
    const { state, events } = run(repeat(nobody, 80));
    expect(events).toEqual([]);
    expect(state.verdict).toEqual({ reason: 'no_person', check: 'one_person' });
  });

  it('a failed check during the countdown cancels it, and stillness starts over', () => {
    const frames = [...repeat(good(), 26), nobody, ...repeat(good(), 15)]; // fails at 2.6 s
    const { state, events } = run(frames);
    expect(events.map((e) => e.event.type)).toEqual(['beep', 'beep', 'cancel']);
    expect(state.phase).toBe('guiding'); // 1.5 s of stillness hasn't passed again yet
  });

  it('moving more than 1 % of the frame cancels the countdown', () => {
    const frames = [...repeat(good(), 18), ...repeat(good('front', 0.02), 6)]; // moves at 1.8 s
    expect(run(frames).events.map((e) => e.event.type)).toEqual(['beep', 'cancel']);
  });

  it('small sway under 1 % still counts as still', () => {
    const sway = Array.from({ length: 60 }, (_, i) => good('front', (i % 2) * 0.004));
    expect(run(sway).events.at(-1)?.event).toEqual({ type: 'capture', manual: false });
  });

  it('works for the side and back views too', () => {
    for (const view of ['side', 'back'] as const) {
      expect(run(repeat(good(view), 60), view).state.phase).toBe('captured');
      expect(run(repeat(good('front'), 60), view).state.phase).toBe('guiding'); // wrong view
    }
  });

  it('the manual shutter takes the photo at any time, once', () => {
    const { state } = run(repeat(nobody, 3));
    const first = shutter(state);
    expect(first.events).toEqual([{ type: 'capture', manual: true }]);
    expect(shutter(first.state).events).toEqual([]);
    expect(step(first.state, good(), 'front', 10_000).events).toEqual([]); // until reset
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

describe('no auto-capture outside the thresholds (a property, FR-B3)', () => {
  it('over 300 random sequences, a capture is always preceded by 4.5 s of passing, still frames', () => {
    const rand = prng(20261110);
    const failing: Frame[] = [
      nobody,
      { ...good(), poses: [good().poses[0]!, good().poses[0]!] }, // two people
      { ...good(), pitchDeg: 4 }, // tilted
      { ...good(), light: { person: 40, background: 40 } }, // too dark
      { ...good(), light: { person: 120, background: 200 } }, // backlit
      { ...good(), poses: [guided('front').map(([x, y, v], i) => [x, y, i === 27 ? 0.3 : v] as const)] },
    ];
    let captures = 0;
    for (let run_ = 0; run_ < 300; run_ += 1) {
      const p = rand() * 0.2; // how often a frame fails in this run
      const frames = Array.from({ length: 120 }, () =>
        rand() < p ? failing[Math.floor(rand() * failing.length)]! : good('front', rand() * 0.004));
      const { events } = run(frames);
      for (const { at, event } of events) {
        if (event.type !== 'capture') continue;
        captures += 1;
        const from = (at - STEADY_MS - COUNTDOWN_S * 1000) / 100;
        for (let i = Math.max(from, 0); i <= at / 100; i += 1) {
          expect(evaluate(frames[i]!, 'front')).toBeNull();
        }
      }
    }
    expect(captures).toBeGreaterThan(20); // the property was exercised, not vacuous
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

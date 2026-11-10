// Taking and checking a check-in photo (prd/07 B5 and §4.2, FR-B3; amended 2026-11-10: the user
// takes the photo, the phone checks it at once, the server repeats every check).
//
// - The self-timer: 10 s by default or 3 s, a beep at each of the last 3 seconds, then one shot.
//   Cancelling it (dropping the state) fires nothing. Pure: the screen feeds the clock and
//   plays the events.
// - The instant check: the native module analyses the taken photo once (`analyzePhoto`), and
//   `checkShot` judges it with the shared rules. One person is still checked first; then, on the
//   phone only, a tilted phone is reported before everything else, because a tilted phone makes
//   the whole-body and distance rules impossible to satisfy together. Otherwise the order is the
//   server's (`evaluate`), which the shared vectors pin.

import { type Frame, type Verdict, type View, evaluate, tilted } from './checks';

/** MediaPipe Pose reports 33 landmarks per person; anything else is a malformed analysis. */
export const LANDMARKS = 33;

export const TIMER_S = 10;
export const TIMER_SHORT_S = 3;
export const BEEPS = 3;

export type TimerEvent = { type: 'beep'; remaining: number } | { type: 'shoot' };
export type Timer = { startedAt: number; seconds: number; beeped: number; done: boolean };

export function startTimer(seconds: number, now: number): Timer {
  return { startedAt: now, seconds, beeped: 0, done: false };
}

/** Whole seconds left, rounded up (what the screen shows). */
export const remaining = (timer: Timer, now: number) =>
  Math.max(0, Math.ceil(timer.seconds - (now - timer.startedAt) / 1000));

/** The timer at `now`: its next state, and the beeps and shot due since the last tick. */
export function tick(timer: Timer, now: number): { timer: Timer; events: TimerEvent[] } {
  if (timer.done) return { timer, events: [] };
  const elapsed = (now - timer.startedAt) / 1000;
  const beeps = Math.min(BEEPS, timer.seconds);
  const events: TimerEvent[] = [];
  let beeped = timer.beeped;
  // beep k (0-based) is due when `beeps - k` seconds are left
  while (beeped < beeps && elapsed >= timer.seconds - (beeps - beeped)) {
    events.push({ type: 'beep', remaining: beeps - beeped });
    beeped += 1;
  }
  if (elapsed >= timer.seconds) {
    events.push({ type: 'shoot' });
    return { timer: { ...timer, beeped, done: true }, events };
  }
  return { timer: { ...timer, beeped }, events };
}

/** What the native side reports for one taken photo. */
export type Analysis = Frame & { error?: string };
/** The shot's tilt, read from the motion sensor when the shutter fired. */
export type ShotTilt = { pitchDeg?: number; rollDeg?: number };

/**
 * The instant check: null when the photo can be used, else the hint to show. The tilt is the one
 * recorded with the shot (the phone may have been picked up since). A photo the native side
 * couldn't analyse, or a malformed pose (not 33 landmarks), fails like an empty one instead of
 * crashing the rules.
 */
export function checkShot(analysis: Analysis, shot: ShotTilt, view: View, t = 1.0): Verdict {
  if (analysis.error !== undefined || analysis.poses.some((pose) => pose.length !== LANDMARKS)) {
    return { reason: 'no_person', check: 'one_person' };
  }
  const frame: Frame = { ...analysis, pitchDeg: shot.pitchDeg, rollDeg: shot.rollDeg };
  if (frame.poses.length === 1 && tilted(frame, t)) return { reason: 'too_tilted', check: 'phone_upright' };
  return evaluate(frame, view, t);
}

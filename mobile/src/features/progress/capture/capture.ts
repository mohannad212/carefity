// The guided capture's state machine (prd/07 §4.2, FR-B3): from a stream of frames to one
// photo, taken automatically only when every check passes and the person has held still.
//
// - guiding: each frame is checked (`checks.ts`); the first failing check's hint is shown.
// - steady: every check passes and no landmark has moved more than 1 % of the frame from
//   where it was when stillness began, for 1.5 s.
// - countdown: 3 seconds with a beep each second. Any failed check, or movement, cancels it.
// - captured: the photo is taken; frames are ignored until `reset`.
// The manual shutter takes the photo at any time: the server repeats every check anyway (B5).
// Pure: the screen feeds frames and the clock, and plays the events.

import { BODY, NOSE, type Frame, type Pose, type Verdict, type View, evaluate } from './checks';

export const STEADY_MS = 1500;
export const STEADY_SHARE = 0.01;
export const COUNTDOWN_S = 3;

export type Phase = 'guiding' | 'countdown' | 'captured';
export type CaptureEvent =
  | { type: 'beep'; remaining: number }
  | { type: 'cancel' }
  | { type: 'capture'; manual: boolean };

export type CaptureState = {
  phase: Phase;
  verdict: Verdict;
  anchor: Pose | null; // where the person was when stillness began
  steadySince: number | null;
  countdownStart: number | null;
  beeped: number; // seconds of the countdown already announced
};

export const initial = (): CaptureState => ({
  phase: 'guiding', verdict: null, anchor: null, steadySince: null, countdownStart: null,
  beeped: 0,
});

const WATCHED = [NOSE, ...BODY];

function moved(anchor: Pose, pose: Pose): boolean {
  return WATCHED.some((i) => {
    const a = anchor[i]!;
    const b = pose[i]!;
    return Math.hypot(a[0] - b[0], a[1] - b[1]) > STEADY_SHARE;
  });
}

function guiding(verdict: Verdict): CaptureState {
  return { ...initial(), verdict };
}

/** One frame at time `now` (ms): the next state, and what the screen should play. */
export function step(
  state: CaptureState, frame: Frame, view: View, now: number,
): { state: CaptureState; events: CaptureEvent[] } {
  if (state.phase === 'captured') return { state, events: [] };
  const verdict = evaluate(frame, view);
  const counting = state.phase === 'countdown';
  if (verdict !== null) {
    return { state: guiding(verdict), events: counting ? [{ type: 'cancel' }] : [] };
  }
  const pose = frame.poses[0]!;
  if (state.anchor === null || moved(state.anchor, pose)) {
    // stillness starts (again) here
    const next = { ...initial(), anchor: pose, steadySince: now };
    return { state: next, events: counting ? [{ type: 'cancel' }] : [] };
  }
  if (!counting) {
    if (now - (state.steadySince ?? now) < STEADY_MS) return { state: { ...state, verdict }, events: [] };
    const next: CaptureState = { ...state, verdict, phase: 'countdown', countdownStart: now, beeped: 1 };
    return { state: next, events: [{ type: 'beep', remaining: COUNTDOWN_S }] };
  }
  const elapsed = (now - (state.countdownStart ?? now)) / 1000;
  if (elapsed >= COUNTDOWN_S) {
    return { state: { ...state, phase: 'captured' }, events: [{ type: 'capture', manual: false }] };
  }
  const events: CaptureEvent[] = [];
  let beeped = state.beeped;
  while (beeped < COUNTDOWN_S && elapsed >= beeped) {
    events.push({ type: 'beep', remaining: COUNTDOWN_S - beeped });
    beeped += 1;
  }
  return { state: { ...state, beeped }, events };
}

/** The shutter button: a photo now, whatever the checks say. */
export function shutter(state: CaptureState): { state: CaptureState; events: CaptureEvent[] } {
  if (state.phase === 'captured') return { state, events: [] };
  return { state: { ...state, phase: 'captured' }, events: [{ type: 'capture', manual: true }] };
}

export const reset = initial;

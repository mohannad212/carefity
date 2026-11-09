// The ghost overlay (prd/07 §4.2): the previous check-in's outline for the same view, drawn
// at 30 % opacity so the user can match their position and distance. Built from the landmarks
// the server stored with that photo (`photos[view].landmarks`), so it shows where the person
// actually stood, not what the phone claimed.

import type { Landmark } from './checks';

export const GHOST_OPACITY = 0.3;
export const MIN_VISIBILITY = 0.5;

/** MediaPipe's body connections: the outline is these segments (face points left out). */
export const BONES: readonly (readonly [number, number])[] = [
  [11, 12], [11, 13], [13, 15], [12, 14], [14, 16], // shoulders, arms
  [11, 23], [12, 24], [23, 24], // torso
  [23, 25], [25, 27], [27, 29], [29, 31], [27, 31], // left leg and foot
  [24, 26], [26, 28], [28, 30], [30, 32], [28, 32], // right leg and foot
];

export type Segment = { x1: number; y1: number; x2: number; y2: number };

/** The outline in the preview's pixels; segments with a hidden end are left out. */
export function outline(
  landmarks: readonly Landmark[] | null | undefined, width: number, height: number,
): Segment[] {
  if (!landmarks || landmarks.length < 33) return [];
  return BONES.flatMap(([a, b]) => {
    const p = landmarks[a]!;
    const q = landmarks[b]!;
    if (p[2] < MIN_VISIBILITY || q[2] < MIN_VISIBILITY) return [];
    return [{ x1: p[0] * width, y1: p[1] * height, x2: q[0] * width, y2: q[1] * height }];
  });
}

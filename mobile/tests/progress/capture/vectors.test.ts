import fs from 'node:fs';
import path from 'node:path';

import { type Frame, type Landmark, type View, evaluate } from '@/features/progress/capture';

// The shared vectors (prd/14 §6): the same frames the server's pytest judges
// (backend/tests/body/test_pose_vectors.py). The phone guides at 1.0, the server checks at 1.2.
type Verdict = { reason: string; check: string } | null;
type Case = {
  name: string; view: View; capture: { pitch_deg?: number; roll_deg?: number };
  poses: Landmark[][]; phone: Verdict; server: Verdict;
};
const vectors = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../../../../backend/tests/vectors/pose_frames_v1.json'), 'utf8'),
) as { version: number; frame: { width: number; height: number };
       light: { person: number; background: number }; cases: Case[] };

function frame(c: Case): Frame {
  return {
    poses: c.poses, width: vectors.frame.width, height: vectors.frame.height,
    pitchDeg: c.capture.pitch_deg, rollDeg: c.capture.roll_deg, light: vectors.light,
  };
}

describe('the shared pose vectors', () => {
  it('is version 1 and has every frame', () => {
    expect(vectors.version).toBe(1);
    expect(vectors.cases.length).toBeGreaterThanOrEqual(24);
  });

  it.each(vectors.cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    expect(evaluate(frame(c), c.view, 1.0)).toEqual(c.phone);
    expect(evaluate(frame(c), c.view, 1.2)).toEqual(c.server);
  });
});

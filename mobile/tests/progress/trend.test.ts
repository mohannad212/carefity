import fs from 'node:fs';
import path from 'node:path';

import {
  type WeighIn, needsTrendNote, pointsIn, trendSeries, weeklyRate,
} from '@/features/progress/trend';

// The shared vectors (prd/14 §6): the same file the server's pytest reads.
type Case = {
  name: string;
  weigh_ins: [string, number][];
  trend: [string, number][];
  weekly_rate_kg: number | null;
  window?: [string, string];
};
const vectors = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../../../backend/tests/vectors/trend_v1.json'), 'utf8'),
) as { version: number; tolerance_kg: number; cases: Case[] };

describe('the shared trend vectors', () => {
  it('is version 1 and has the cases', () => {
    expect(vectors.version).toBe(1);
    expect(vectors.cases.length).toBeGreaterThanOrEqual(9);
  });

  it.each(vectors.cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    const w = c.weigh_ins as WeighIn[];
    const got = c.window ? pointsIn(w, c.window[0], c.window[1]) : trendSeries(w);
    expect(got.map(([d]) => d)).toEqual(c.trend.map(([d]) => d));
    got.forEach(([, kg], i) => {
      expect(Math.abs(kg - c.trend[i]![1])).toBeLessThanOrEqual(vectors.tolerance_kg);
    });
    const rate = weeklyRate(w);
    if (c.weekly_rate_kg === null) expect(rate).toBeNull();
    else expect(Math.abs(rate! - c.weekly_rate_kg)).toBeLessThanOrEqual(vectors.tolerance_kg);
  });
});

describe('the trend note', () => {
  it('shows past 3 % and not under it', () => {
    expect(needsTrendNote(83, 80)).toBe(true); // 3.75 %
    expect(needsTrendNote(82.3, 80)).toBe(false); // 2.9 %
    expect(needsTrendNote(77.5, 80)).toBe(true);
  });
});

// The weight trend on the phone (prd/07 §3, B3), for the live chart: the same EWMA as the
// server's `app/engine/core/trend.py`, with α = 0.10 a day. A weigh-in after a gap of `g` days
// counts with `α_eff = 1 − 0.9^g`; days without one don't move the trend; several on a day count
// as their mean. The weekly rate is the server's `weight_rate`: a least-squares line through the
// daily means, needing 3+ days that span a week. Both sides run `backend/tests/vectors/
// trend_v1.json` (`tests/progress/trend.test.ts`), so the chart and the engine agree.
//
// Dates are local calendar days as `YYYY-MM-DD` strings, like the API's `local_date`.

export const ALPHA = 0.1;
/** A weigh-in this far (as a fraction) from the trend gets the "daily weight changes" note. */
export const NOTE_THRESHOLD = 0.03;

export type WeighIn = readonly [day: string, kg: number];
export type TrendPoint = readonly [day: string, kg: number];

const DAY_MS = 86_400_000;

function dayNumber(day: string): number {
  const [y, m, d] = day.split('-').map(Number);
  return Date.UTC(y!, m! - 1, d!) / DAY_MS;
}

export function dailyMeans(weighIns: readonly WeighIn[]): TrendPoint[] {
  const byDay = new Map<string, number[]>();
  for (const [day, kg] of weighIns) {
    const list = byDay.get(day);
    if (list) list.push(kg);
    else byDay.set(day, [kg]);
  }
  return [...byDay.keys()]
    .sort()
    .map((day) => {
      const v = byDay.get(day)!;
      return [day, v.reduce((a, b) => a + b, 0) / v.length] as const;
    });
}

/** The trend on each day that had a weigh-in, oldest first. */
export function trendSeries(weighIns: readonly WeighIn[]): TrendPoint[] {
  const series: TrendPoint[] = [];
  for (const [day, kg] of dailyMeans(weighIns)) {
    const last = series[series.length - 1];
    if (!last) {
      series.push([day, kg]);
      continue;
    }
    const gap = dayNumber(day) - dayNumber(last[0]);
    const alpha = 1 - (1 - ALPHA) ** gap;
    series.push([day, last[1] + alpha * (kg - last[1])]);
  }
  return series;
}

/** The trend on the weigh-in days in `[start, end]`, computed over everything passed. */
export function pointsIn(weighIns: readonly WeighIn[], start: string, end: string): TrendPoint[] {
  return trendSeries(weighIns).filter(([day]) => day >= start && day <= end);
}

/** kg a week, or null with fewer than 3 days or under a week between the first and last. */
export function weeklyRate(weighIns: readonly WeighIn[]): number | null {
  const means = dailyMeans(weighIns);
  if (means.length < 3) return null;
  const origin = dayNumber(means[0]![0]);
  if (dayNumber(means[means.length - 1]![0]) - origin < 7) return null;
  const xs = means.map(([d]) => dayNumber(d) - origin);
  const ys = means.map(([, kg]) => kg);
  const mx = xs.reduce((a, b) => a + b, 0) / xs.length;
  const my = ys.reduce((a, b) => a + b, 0) / ys.length;
  let sxx = 0;
  let sxy = 0;
  for (let i = 0; i < xs.length; i++) {
    sxx += (xs[i]! - mx) ** 2;
    sxy += (xs[i]! - mx) * (ys[i]! - my);
  }
  return sxx ? (sxy / sxx) * 7 : 0;
}

/** True when a weigh-in is more than 3 % off the trend (prd/07 §3's water-and-food note). */
export function needsTrendNote(kg: number, trendKg: number): boolean {
  return trendKg > 0 && Math.abs(kg - trendKg) / trendKg > NOTE_THRESHOLD;
}

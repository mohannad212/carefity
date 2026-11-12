// Weight on Progress (prd/07 §3, B3): the entries from `GET /v1/weights`, the trend and the
// weekly rate computed on the phone with `trend.ts` (the server's formula, on shared vectors),
// and manual entry through `PUT /v1/weights/{id}` with an id from the phone.
import { type ApiClient, api } from '@/api/client';
import type { Schemas } from '@/api/endpoints';
import { newId } from '@/api/ids';
import { localDate, localInstant, timeZone } from '@/format/dates';

import { type TrendPoint, type WeighIn, needsTrendNote, trendSeries, weeklyRate } from '../trend';

export type WeightEntry = Schemas['WeightOut'];

export const weightKeys = { all: ['weights'] as const };

/** The server's limits for `weight_kg` (`WeightIn`), checked before sending. */
export const MIN_KG = 25;
export const MAX_KG = 350;

/** The chart shows the last 90 days; 180 are fetched so the trend has history to start from. */
export const SHOWN_DAYS = 90;
const FETCHED_DAYS = 180;

function daysAgo(days: number, today: Date): string {
  const d = new Date(today);
  d.setDate(d.getDate() - days);
  return localDate(d);
}

export async function fetchWeights(client: ApiClient = api, today: Date = new Date()): Promise<WeightEntry[]> {
  const from = daysAgo(FETCHED_DAYS, today);
  const out = await client.get<{ entries: WeightEntry[] }>(`/v1/weights?from=${from}&to=${localDate(today)}`);
  return out.entries;
}

export function saveWeight(kg: number, client: ApiClient = api, now: Date = new Date()): Promise<WeightEntry> {
  if (!(kg >= MIN_KG && kg <= MAX_KG)) throw new RangeError(`weight must be ${MIN_KG}-${MAX_KG} kg`);
  return client.request<WeightEntry>('PUT', `/v1/weights/${newId(now.getTime())}`, {
    body: { measured_at: localInstant(now), timezone: timeZone(), weight_kg: kg, source: 'manual' },
    maxAttempts: 3,
  });
}

export type WeightSummary = {
  /** Daily means of the shown window, as dots. */
  dots: TrendPoint[];
  /** The trend on those days, computed over everything fetched. */
  trend: TrendPoint[];
  /** kg a week, or null while there's too little data (`weeklyRate`). */
  rate: number | null;
  /** The latest entry is more than 3% off the trend: show the water-and-food note. */
  note: boolean;
  latest: TrendPoint | null;
};

export function summarise(entries: readonly WeightEntry[], today: Date = new Date()): WeightSummary {
  const weighIns: WeighIn[] = entries.map((e) => [e.local_date, e.weight_kg] as const);
  const start = daysAgo(SHOWN_DAYS, today);
  const allTrend = trendSeries(weighIns);
  const trend = allTrend.filter(([day]) => day >= start);
  const shown = weighIns.filter(([day]) => day >= start);
  const byDay = new Map<string, number[]>();
  for (const [day, kg] of shown) byDay.set(day, [...(byDay.get(day) ?? []), kg]);
  const dots = [...byDay.entries()].sort(([a], [b]) => (a < b ? -1 : 1))
    .map(([day, v]) => [day, v.reduce((x, y) => x + y, 0) / v.length] as const);
  const latest = dots[dots.length - 1] ?? null;
  const latestTrend = allTrend[allTrend.length - 1];
  return {
    dots,
    trend,
    rate: weeklyRate(shown),
    note: latest != null && latestTrend != null && needsTrendNote(latest[1], latestTrend[1]),
    latest,
  };
}

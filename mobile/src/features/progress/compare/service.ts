// Comparing check-ins (prd/07 §4.7, prd/02 §5.12): the complete check-ins, the pair a free
// account may compare (first vs latest, `00 §5`), the server's aligned comparison, and neutral
// labels ("Week 0", "Week 8") counted from the first check-in (B9).
import { type ApiClient, api } from '@/api/client';
import type { Schemas } from '@/api/endpoints';

import type { Checkin } from '../checkin/service';

export type Comparison = Schemas['Comparison'];
export type Crop = Schemas['Crop'];

export const compareKeys = {
  list: ['checkins', 'complete'] as const,
  pair: (from: string, to: string) => ['checkins', 'compare', from, to] as const,
};

/** Complete check-ins, oldest first. */
export async function completeCheckins(client: ApiClient = api): Promise<Checkin[]> {
  const page = await client.get<{ items: Checkin[] }>('/v1/checkins?limit=50');
  return page.items.filter((c) => c.status === 'complete').sort((a, b) => a.sequence_no - b.sequence_no);
}

export function compare(from: string, to: string, client: ApiClient = api): Promise<Comparison> {
  return client.get<Comparison>(`/v1/checkins/compare?from=${from}&to=${to}`);
}

/** The pair a free account may compare: the first and the latest. */
export function freePair(checkins: readonly Checkin[]): [string, string] | null {
  if (checkins.length < 2) return null;
  return [checkins[0]!.id, checkins[checkins.length - 1]!.id];
}

export function allowed(pro: boolean, checkins: readonly Checkin[], from: string, to: string): boolean {
  if (pro) return from !== to;
  const pair = freePair(checkins);
  return pair != null && ((pair[0] === from && pair[1] === to) || (pair[0] === to && pair[1] === from));
}

const DAY_MS = 86_400_000;
const dayNumber = (day: string) => {
  const [y, m, d] = day.split('-').map(Number);
  return Date.UTC(y!, m! - 1, d!) / DAY_MS;
};

/** Whole weeks since the first check-in: "Week 0" for the first. */
export function weekOf(first: Checkin, c: Checkin): number {
  return Math.max(0, Math.floor((dayNumber(c.local_date) - dayNumber(first.local_date)) / 7));
}

/**
 * Where to draw a photo so that its `box` (normalised [x0, y0, x1, y1], possibly past an edge)
 * fills a frame `frameWidth` wide: the image's size and offset in the frame.
 */
export function placement(box: readonly number[], photo: { width: number; height: number }, frameWidth: number) {
  const [x0, y0, x1] = box as [number, number, number, number];
  const scale = frameWidth / ((x1 - x0) * photo.width);
  return {
    width: photo.width * scale,
    height: photo.height * scale,
    left: -x0 * photo.width * scale,
    top: -y0 * photo.height * scale,
  };
}

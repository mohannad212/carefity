// Ids the phone makes (prd/01 §2.2): UUIDv7, so an offline meal keeps its identity when it
// syncs. The server accepts an id only if its embedded time is within 30 days in the past and
// 5 minutes in the future, so a phone whose clock is off by more than 5 minutes stamps new ids
// with the server-adjusted time instead (prd/08 §7, "Clock check"). `occurred_at` is never
// adjusted: it stays the phone's local time with its offset.
import { getRandomValues } from 'expo-crypto';
import { v7 } from 'uuid';

export const CLOCK_SKEW_LIMIT_MS = 5 * 60 * 1000;

let offsetMs = 0;

/** Record the server's clock (`server_time` from `GET /me`) against the phone's. */
export function observeServerTime(serverTime: string, phoneNow: number = Date.now()): void {
  const skew = Date.parse(serverTime) - phoneNow;
  if (Number.isNaN(skew)) return;
  offsetMs = Math.abs(skew) > CLOCK_SKEW_LIMIT_MS ? skew : 0;
}

/** The offset applied to new ids' timestamps: 0 unless the phone clock is off by over 5 minutes. */
export function clockOffsetMs(): number {
  return offsetMs;
}

export function resetClockOffset(): void {
  offsetMs = 0;
}

/** A new UUIDv7, for entities (meals, items) and for idempotency keys. */
export function newId(phoneNow: number = Date.now()): string {
  return v7({ msecs: phoneNow + offsetMs, random: getRandomValues(new Uint8Array(16)) });
}

/** The instant embedded in a UUIDv7's first 48 bits, in milliseconds. */
export function idTime(id: string): number {
  return parseInt(id.replace(/-/g, '').slice(0, 12), 16);
}

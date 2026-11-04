// What the query cache persists (prd/08 §6.2), the outage banner's 10 seconds, and the clock
// check for new UUIDv7 ids (prd/08 §7, prd/01 §2.2).
import { clockOffsetMs, idTime, newId, observeServerTime, resetClockOffset } from '@/api/ids';
import { shouldPersist } from '@/api/queryClient';
import { showUnavailableBanner } from '@/api/status';
import { localInstant } from '@/format/dates';

describe('shouldPersist', () => {
  const ok = { status: 'success' } as never;
  it.each([
    [['me'], true],
    [['config'], true],
    [['day', '2026-11-03'], true],
    [['day', '2026-11-02'], false],
    [['meals'], false],
    [['profile'], true],
    [['plan', 'active'], true],
    [['plan', 'p1'], false],
    [['exercise-progress'], true],
    [['workout', 'active'], false],
    [['foods', 'search', 'egg', false], false],
  ])('%j → %p', (queryKey, expected) => {
    expect(shouldPersist({ queryKey, state: ok }, '2026-11-03')).toBe(expected);
  });

  it('never persists a failed query', () => {
    expect(shouldPersist({ queryKey: ['me'], state: { status: 'error' } as never }, '2026-11-03')).toBe(false);
  });
});

it('shows the outage banner only after 10 seconds', () => {
  expect(showUnavailableBanner(null, 50_000)).toBe(false);
  expect(showUnavailableBanner(45_000, 50_000)).toBe(false);
  expect(showUnavailableBanner(40_000, 50_000)).toBe(true);
});

describe('ids', () => {
  afterEach(resetClockOffset);
  const phone = Date.parse('2026-11-03T12:00:00Z');

  it('makes version-7 ids carrying the phone time', () => {
    const id = newId(phone);
    expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(idTime(id)).toBe(phone);
  });

  it('ignores a skew of up to 5 minutes', () => {
    observeServerTime('2026-11-03T12:04:00Z', phone);
    expect(clockOffsetMs()).toBe(0);
    expect(idTime(newId(phone))).toBe(phone);
  });

  it('stamps ids with server time when the phone is off by more than 5 minutes', () => {
    observeServerTime('2026-11-03T11:00:00Z', phone); // the phone is an hour fast
    expect(clockOffsetMs()).toBe(-3600_000);
    expect(idTime(newId(phone))).toBe(Date.parse('2026-11-03T11:00:00Z'));
  });

  it('ids made in the same millisecond still differ', () => {
    const ids = new Set(Array.from({ length: 1000 }, () => newId(phone)));
    expect(ids.size).toBe(1000);
  });
});

it('writes local instants with the phone offset, never Z', () => {
  expect(localInstant(new Date('2026-11-03T12:00:00Z'))).toMatch(/^2026-11-0[34]T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$/);
});

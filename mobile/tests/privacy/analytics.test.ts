// PR-5 and PR-8 (prd/14 §8): the analytics allowlist rejects unknown and health properties, and
// in the EEA, UK and Switzerland PostHog isn't even created before the `analytics` consent.
import { COMMON, EVENTS, checkEvent } from '@/analytics/allowlist';
import { Analytics, type AnalyticsClient, analyticsAllowed } from '@/analytics/posthog';
import { isoWeek } from '@/analytics/AnalyticsBridge';

function fakeClient() {
  const calls: [string, ...unknown[]][] = [];
  const client: AnalyticsClient = {
    capture: (e, p) => calls.push(['capture', e, p]),
    screen: (n) => calls.push(['screen', n]),
    identify: (id) => calls.push(['identify', id]),
    register: (p) => calls.push(['register', p]),
    reset: () => calls.push(['reset']),
    optOut: () => calls.push(['optOut']),
  };
  return { client, calls };
}

describe('PR-5: the allowlist', () => {
  it('passes a listed event with listed properties of the right type', () => {
    expect(checkEvent('meal_logged', { source: 'photo', item_count: 2, used_fallback: false, depth_source: 'monocular',
                                       portion_adjusted: true, platform: 'ios' })).toEqual(expect.objectContaining({ ok: true }));
  });

  it.each([
    ['an unknown event', 'meal_photo_taken', {}],
    ['an unknown property', 'meal_logged', { source: 'photo', meal_id: 'x' }],
    ['calories', 'meal_logged', { kcal: 540 }],
    ['a weight', 'weight_logged', { source: 'manual', weight_kg: 82.4 }],
    ['macros', 'meal_logged', { protein_g: 40 }],
    ['a food name under an allowed property', 'meal_logged', { source: 'Chicken breast, grilled' }],
    ['chat text', 'coach_message_sent', { tier: 'free', text: 'my knee hurts' }],
    ['a wrong type', 'meal_logged', { item_count: '2' }],
    ['a non-finite number', 'meal_logged', { item_count: Number.NaN }],
  ])('rejects %s', (_label, event, props) => {
    expect(checkEvent(event, props as never).ok).toBe(false);
  });

  it('lists no health field anywhere', () => {
    const names = [...Object.keys(COMMON), ...Object.values(EVENTS).flatMap((p) => Object.keys(p))];
    const health = /kcal|protein|carb|fat|weight|body|height|food|meal_name|injur|exclusion|message|text|note|inbody/i;
    expect(names.filter((n) => health.test(n))).toEqual([]);
  });

  it('a rejected event never reaches PostHog', () => {
    const { client, calls } = fakeClient();
    const a = new Analytics(() => client);
    a.update({ region: 'US', consent: undefined, userId: 'u1', common: {} });
    calls.length = 0;
    expect(a.track('meal_logged', { source: 'photo', kcal: 540 }).ok).toBe(false);
    expect(calls).toEqual([]);
    expect(a.rejected).toEqual([{ event: 'meal_logged', reason: 'property kcal is not allowlisted for meal_logged' }]);
    expect(a.track('meal_logged', { source: 'photo', item_count: 1 }).ok).toBe(true);
    expect(calls).toEqual([['capture', 'meal_logged', { source: 'photo', item_count: 1 }]]);
  });
});

describe('PR-8: consent in the EEA, UK and Switzerland', () => {
  it('needs consent there (and where the region is unknown); elsewhere it is on until switched off', () => {
    for (const region of ['DE', 'fr', 'GB', 'CH', 'NO', null]) {
      expect([analyticsAllowed(region, undefined), analyticsAllowed(region, false), analyticsAllowed(region, true)]).toEqual([false, false, true]);
    }
    for (const region of ['US', 'JO', 'SA']) {
      expect([analyticsAllowed(region, undefined), analyticsAllowed(region, false), analyticsAllowed(region, true)]).toEqual([true, false, true]);
    }
  });

  it('in an EEA locale PostHog is not created before consent, and is retired when it is withdrawn', () => {
    const { client, calls } = fakeClient();
    const create = jest.fn(() => client);
    const a = new Analytics(create);
    a.update({ region: 'DE', consent: undefined, userId: 'u1', common: { platform: 'ios' } });
    a.track('$screen', { $screen_name: 'Today' });
    a.track('meal_logged', { source: 'photo' });
    expect(create).not.toHaveBeenCalled();
    expect(a.initialised).toBe(false);

    a.update({ region: 'DE', consent: true, userId: 'u1', common: { platform: 'ios' } });
    expect(create).toHaveBeenCalledTimes(1);
    a.track('$screen', { $screen_name: 'Today' });
    expect(calls).toEqual([['register', { platform: 'ios' }], ['identify', 'u1'], ['screen', 'Today']]);

    a.update({ region: 'DE', consent: false, userId: 'u1', common: {} });
    expect(a.initialised).toBe(false);
    expect(calls.slice(-2)).toEqual([['optOut'], ['reset']]);
    a.track('meal_logged', { source: 'photo' });
    expect(calls.filter((c) => c[0] === 'capture')).toEqual([]);
  });

  it('without a PostHog key nothing is created anywhere', () => {
    const a = new Analytics(null);
    a.update({ region: 'US', consent: true, userId: 'u1', common: {} });
    expect(a.initialised).toBe(false);
    expect(a.track('restore_completed').ok).toBe(true);
  });
});

it('signup_week is the ISO week', () => {
  expect(isoWeek(new Date(2026, 10, 3))).toBe('2026-W45');
  expect(isoWeek(new Date(2027, 0, 1))).toBe('2026-W53');
});

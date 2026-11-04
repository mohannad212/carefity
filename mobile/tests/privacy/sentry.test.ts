// PR-4 (prd/14 §8): an exception carrying health fields in its context reaches Sentry's
// transport with those fields removed. This runs the real Sentry SDK with a test transport.
import * as Sentry from '@sentry/react-native';

import { ApiError } from '@/api/errors';
import { initSentry, isSensitive, reportError, scrubBreadcrumb, scrubEvent } from '@/errors/sentry';

it('scrubs health data, credentials and bodies wherever they sit', () => {
  const event = scrubEvent({
    message: 'Saving failed',
    extra: { meal: { kcal: 540, items: [{ display_name: 'Chicken' }] }, weight_kg: 82, screen: 'Review', note: 'after gym' },
    contexts: { form: { email: 'lina@example.com', password: 'x', birth_date: '1994-03-14', step: 2 } },
    request: { url: 'https://api/v1/meals/1', data: '{"kcal":540}', cookies: 'a=b', query_string: 'q=rice',
               headers: { Authorization: 'Bearer t', 'X-Request-Id': 'req-1' } },
    user: { id: 'u1', email: 'lina@example.com', ip_address: '1.2.3.4' },
  });
  expect(event).toEqual({
    message: '[removed]',
    extra: { meal: { kcal: '[removed]', items: '[removed]' }, weight_kg: '[removed]', screen: 'Review', note: '[removed]' },
    contexts: { form: { email: '[removed]', password: '[removed]', birth_date: '[removed]', step: 2 } },
    request: { url: 'https://api/v1/meals/1', headers: { Authorization: '[removed]', 'X-Request-Id': 'req-1' } },
    user: { id: 'u1' },
  });
  expect(['quantity_g', 'body_fat_pct', 'waist_cm', 'Protein_G'].every(isSensitive)).toBe(true);
  expect(scrubBreadcrumb({ category: 'fetch', data: { url: '/v1/meals/1', body: '{"kcal":1}', status_code: 201 } }))
    .toEqual({ category: 'fetch', data: { url: '/v1/meals/1', status_code: 201 } });
});

it('without a DSN nothing starts', () => {
  expect(initSentry(undefined)).toBe(false);
});

it('PR-4: a raised exception with health fields reaches the transport without them', async () => {
  const sent: string[] = [];
  const transport = () => ({
    send: async (envelope: unknown) => {
      sent.push(JSON.stringify(envelope));
      return {};
    },
    flush: async () => true,
  });
  initSentry('https://key@o0.ingest.sentry.io/0', () => ({
    init: (options) => Sentry.init({ ...options, transport, enableNative: false, defaultIntegrations: false }),
    captureException: (error, hint) => Sentry.captureException(error, hint as never),
  }));
  Sentry.setContext('meal', { kcal: 540, protein_g: 40, display_name: 'Chicken breast', source: 'photo' });
  Sentry.setExtra('weight_kg', 82.4);
  Sentry.addBreadcrumb({ category: 'fetch', data: { url: '/v1/meals/1', body: '{"quantity_g":200}' } });
  reportError(new ApiError({ status: 500, code: 'INTERNAL', message: 'boom', details: {}, requestId: 'req_7f3a', retryAfter: null }));
  await (Sentry.flush as (timeout?: number) => Promise<boolean>)(2000);

  const all = sent.join('\n');
  expect(all).toContain('req_7f3a'); // the request id tag, for support
  expect(all).toContain('"source":"photo"');
  // A leaked number would follow its key's colon. A bare '540' also matches random hex ids
  // (trace_id, event_id), which once failed this test with the scrubbing working.
  for (const leaked of [':540', '"protein_g":40', 'Chicken breast', ':82.4', 'quantity_g\\":200']) expect(all).not.toContain(leaked);
});

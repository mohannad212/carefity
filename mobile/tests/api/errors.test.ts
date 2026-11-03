// The error mapping (prd/02 §3): the envelope becomes ApiError; a body that isn't the envelope
// falls back to a code for its status; Retry-After as seconds or a date; what is retryable.
import { ApiError, NetworkError, backoffMs, isRetryable, parseRetryAfter, toApiError } from '@/api/errors';

const headers = (h: Record<string, string> = {}) => new Headers(h);

describe('toApiError', () => {
  it('reads the envelope', () => {
    const body = JSON.stringify({ error: { code: 'QUOTA_EXHAUSTED', message: 'Used 5 of 5', details: { used: 5 }, request_id: 'r-1' } });
    const e = toApiError(429, headers({ 'Retry-After': '30' }), body);
    expect(e).toMatchObject({ status: 429, code: 'QUOTA_EXHAUSTED', message: 'Used 5 of 5', details: { used: 5 }, requestId: 'r-1', retryAfter: 30 });
  });

  it.each([
    [502, '<html>Bad gateway</html>', 'INTERNAL_ERROR'],
    [503, '', 'SERVICE_UNAVAILABLE'],
    [404, 'not json', 'NOT_FOUND'],
    [401, '{"detail":"x"}', 'UNAUTHORIZED'],
    [418, '', 'MALFORMED_REQUEST'],
  ])('falls back on the status for %i with a body that is not the envelope', (status, body, code) => {
    const e = toApiError(status, headers({ 'X-Request-Id': 'from-header' }), body);
    expect(e.code).toBe(code);
    expect(e.requestId).toBe('from-header');
    expect(e.details).toEqual({});
  });

  it('keeps an unknown code, so a new server code reaches the generic handler by status', () => {
    const e = toApiError(409, headers(), JSON.stringify({ error: { code: 'SOMETHING_NEW', message: 'm', details: {} } }));
    expect(e.code).toBe('SOMETHING_NEW');
    expect(e.status).toBe(409);
  });
});

it('parses Retry-After as seconds or an HTTP date', () => {
  const now = Date.parse('2026-11-03T12:00:00Z');
  expect(parseRetryAfter('120', now)).toBe(120);
  expect(parseRetryAfter('Tue, 03 Nov 2026 12:00:10 GMT', now)).toBe(10);
  expect(parseRetryAfter(null, now)).toBeNull();
  expect(parseRetryAfter('soon', now)).toBeNull();
});

it.each([
  [new NetworkError('offline'), true],
  [new ApiError({ status: 500, code: 'INTERNAL_ERROR', message: '' }), true],
  [new ApiError({ status: 503, code: 'INFERENCE_UNAVAILABLE', message: '' }), true],
  [new ApiError({ status: 429, code: 'RATE_LIMITED', message: '' }), true],
  [new ApiError({ status: 409, code: 'IDEMPOTENCY_IN_PROGRESS', message: '' }), true],
  [new ApiError({ status: 429, code: 'QUOTA_EXHAUSTED', message: '' }), false],
  [new ApiError({ status: 429, code: 'TOO_MANY_ATTEMPTS', message: '' }), false],
  [new ApiError({ status: 409, code: 'VERSION_CONFLICT', message: '' }), false],
  [new ApiError({ status: 422, code: 'VALIDATION_ERROR', message: '' }), false],
  [new Error('a bug'), false],
])('isRetryable(%p) is %p', (error, expected) => {
  expect(isRetryable(error)).toBe(expected);
});

it('backs off exponentially from 1 s to 60 s, and Retry-After wins when longer', () => {
  const max = () => 1;
  expect([1, 2, 3, 4, 7, 20].map((a) => backoffMs(a, null, max))).toEqual([1000, 2000, 4000, 8000, 60000, 60000]);
  expect(backoffMs(1, 30, max)).toBe(30000);
  expect(backoffMs(1, null, () => 0)).toBe(1000); // never below 1 s
});

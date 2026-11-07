// prd/08 §6.1 and prd/02 §7.3, against a fake server with the real refresh rules: headers, one
// idempotency key per operation, one refresh at a time, sign-out only on the listed codes,
// retries with Retry-After, and 426.
import { type FetchLike, createApiClient } from '@/api/client';
import { ApiError, NetworkError } from '@/api/errors';

import { harness, json, memorySession, problem } from './fakeServer';

describe('headers and idempotency keys', () => {
  it('sends the app headers, and an Idempotency-Key only on writes outside /auth', async () => {
    const h = harness();
    h.server.handler = () => json(200, { ok: true });
    await h.client.get('/v1/me');
    await h.client.request('PUT', '/v1/meals/m1', { body: { items: [] } });
    await h.client.request('POST', '/v1/auth/logout');
    const [get, put, logout] = h.server.calls;
    expect(get?.headers).toMatchObject({
      authorization: 'Bearer access-1', 'x-app-version': '1.0.0', 'x-platform': 'ios', 'x-device-id': 'device-1',
    });
    expect(get?.headers['x-request-id']).toMatch(/^[0-9a-f-]{36}$/);
    expect(get?.headers['idempotency-key']).toBeUndefined();
    expect(put?.headers['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
    expect(put?.headers['content-type']).toBe('application/json');
    expect(logout?.headers['idempotency-key']).toBeUndefined();
  });

  it('reuses one key for every retry of an operation, and a new key for the next one', async () => {
    const h = harness();
    let n = 0;
    h.server.handler = () => (++n < 3 ? problem(503, 'SERVICE_UNAVAILABLE') : json(200, {}));
    await h.client.request('PUT', '/v1/meals/m1', { body: {}, maxAttempts: 3 });
    await h.client.request('PUT', '/v1/meals/m1', { body: {} });
    const keys = h.server.calls.map((c) => c.headers['idempotency-key']);
    expect(new Set(keys.slice(0, 3)).size).toBe(1);
    expect(keys[3]).not.toBe(keys[0]);
  });

  it('keeps the key the caller passes (the outbox op_id)', async () => {
    const h = harness();
    await h.client.request('DELETE', '/v1/meals/m1', { idempotencyKey: 'op-42' });
    expect(h.server.calls[0]?.headers['idempotency-key']).toBe('op-42');
  });
});

describe('one refresh at a time', () => {
  it('ten requests that all hit TOKEN_EXPIRED cause one refresh, all succeed, and nobody signs out', async () => {
    const h = harness();
    h.server.generation = 1;
    // The access token has expired: the server wants generation 2.
    let expired = true;
    h.server.handler = (call) => {
      if (expired && call.headers.authorization === 'Bearer access-1') return problem(401, 'TOKEN_EXPIRED');
      return h.server.authorized(call) ? json(200, { path: call.path }) : problem(401, 'UNAUTHORIZED');
    };
    const results = await Promise.all(Array.from({ length: 10 }, (_, i) => h.client.get<{ path: string }>(`/v1/days/2026-11-0${i % 9 + 1}`)));
    expired = false;
    expect(results).toHaveLength(10);
    expect(h.server.refreshCalls).toBe(1);
    expect(h.server.revoked).toBe(false);
    expect(h.events.signedOut).not.toHaveBeenCalled();
    expect(h.session.accessToken()).toBe('access-2');
  });

  it('negative control: two refreshes with the same token would revoke the session', async () => {
    const h = harness();
    const send = () => h.server.fetch('https://api.test/v1/auth/refresh', {
      method: 'POST', body: JSON.stringify({ refresh_token: 'refresh-1' }),
    });
    expect((await send()).status).toBe(200);
    const second = await send();
    expect(second.status).toBe(401);
    expect((await second.json()).error.code).toBe('REFRESH_TOKEN_REUSED');
  });

  it('a request sent with a token that was replaced meanwhile retries without a second refresh', async () => {
    const h = harness();
    await h.client.refresh(); // now generation 2
    h.server.handler = (call) => (h.server.authorized(call) ? json(200, {}) : problem(401, 'TOKEN_EXPIRED'));
    // Simulate a request that left with the old token: the store returns it for the first send.
    const real = h.session.accessToken;
    let first = true;
    h.session.accessToken = () => (first ? ((first = false), 'access-1') : real());
    await h.client.get('/v1/me');
    expect(h.server.refreshCalls).toBe(1);
  });
});

describe('signing out only on the listed codes', () => {
  it.each(['REFRESH_TOKEN_INVALID', 'REFRESH_TOKEN_REUSED'])('signs out when the refresh says %s', async (code) => {
    const h = harness();
    h.server.handler = () => problem(401, 'TOKEN_EXPIRED');
    if (code === 'REFRESH_TOKEN_REUSED') h.server['used'].add('refresh-1');
    else h.server.revoked = true;
    await expect(h.client.get('/v1/me')).rejects.toMatchObject({ code });
    expect(h.events.signedOut).toHaveBeenCalledWith(code);
    expect(h.session.cleared).toBe(1);
  });

  it('signs out on 410 ACCOUNT_DELETION_PENDING', async () => {
    const h = harness();
    h.server.handler = () => problem(410, 'ACCOUNT_DELETION_PENDING');
    await expect(h.client.get('/v1/me')).rejects.toMatchObject({ code: 'ACCOUNT_DELETION_PENDING' });
    expect(h.events.signedOut).toHaveBeenCalledWith('ACCOUNT_DELETION_PENDING');
  });

  it.each([
    [401, 'INVALID_CREDENTIALS'],
    [401, 'OAUTH_TOKEN_INVALID'],
    [403, 'FORBIDDEN'],
    [403, 'REAUTH_REQUIRED'],
    [404, 'NOT_FOUND'],
  ])('does not sign out on %i %s', async (status, code) => {
    const h = harness();
    h.server.handler = () => problem(status, code);
    await expect(h.client.get('/v1/me')).rejects.toMatchObject({ status, code });
    expect(h.events.signedOut).not.toHaveBeenCalled();
    expect(h.session.cleared).toBe(0);
  });

  it('a 401 that survives one refresh is thrown, not retried forever, and does not sign out', async () => {
    const h = harness();
    h.server.handler = () => problem(401, 'UNAUTHORIZED');
    await expect(h.client.get('/v1/me')).rejects.toMatchObject({ code: 'UNAUTHORIZED' });
    expect(h.server.refreshCalls).toBe(1);
    expect(h.events.signedOut).not.toHaveBeenCalled();
  });

  it('a refresh that fails on the network keeps the session', async () => {
    const h = harness();
    const fetch = h.server.fetch;
    h.server.handler = () => problem(401, 'TOKEN_EXPIRED');
    const offline = harness({
      fetch: async (url, init) => {
        if (url.endsWith('/v1/auth/refresh')) throw new TypeError('Network request failed');
        return fetch(url, init);
      },
    });
    offline.server.handler = () => problem(401, 'TOKEN_EXPIRED');
    await expect(offline.client.get('/v1/me')).rejects.toBeInstanceOf(NetworkError);
    expect(offline.events.signedOut).not.toHaveBeenCalled();
    expect(offline.session.cleared).toBe(0);
  });
});

describe('retries', () => {
  it('a read retries a 503 after Retry-After, then succeeds', async () => {
    const h = harness();
    let n = 0;
    h.server.handler = () => (++n === 1 ? problem(503, 'SERVICE_UNAVAILABLE', {}, { 'Retry-After': '5' }) : json(200, { ok: 1 }));
    await expect(h.client.get('/v1/me')).resolves.toEqual({ ok: 1 });
    expect(h.sleeps).toEqual([5000]);
    expect(h.events.serviceAvailable).toHaveBeenCalledWith(false);
    expect(h.events.serviceAvailable).toHaveBeenLastCalledWith(true);
  });

  it('a read gives up after 3 attempts', async () => {
    const h = harness({ fetch: async () => { throw new TypeError('Network request failed'); } });
    await expect(h.client.get('/v1/me')).rejects.toBeInstanceOf(NetworkError);
    expect(h.sleeps).toHaveLength(2);
  });

  it('retries IDEMPOTENCY_IN_PROGRESS and 429, but never another 4xx', async () => {
    const h = harness();
    const script = [problem(409, 'IDEMPOTENCY_IN_PROGRESS', {}, { 'Retry-After': '2' }), problem(429, 'RATE_LIMITED', {}, { 'Retry-After': '1' }), json(200, {})];
    h.server.handler = () => script.shift()!;
    await h.client.request('POST', '/v1/coach/messages', { body: {}, maxAttempts: 3 });
    // Retry-After 2 s beats the 1 s jittered backoff; then the backoff and Retry-After agree on 1 s.
    expect(h.sleeps).toEqual([2000, 1000]);

    const v = harness();
    v.server.handler = () => problem(422, 'VALIDATION_ERROR');
    await expect(v.client.get('/v1/me')).rejects.toMatchObject({ code: 'VALIDATION_ERROR' });
    expect(v.server.calls).toHaveLength(1);

    const q = harness();
    q.server.handler = () => problem(429, 'QUOTA_EXHAUSTED');
    await expect(q.client.get('/v1/me')).rejects.toMatchObject({ code: 'QUOTA_EXHAUSTED' });
    expect(q.server.calls).toHaveLength(1);
  });

  it('a write is one attempt by default: the outbox owns its retries', async () => {
    const h = harness();
    h.server.handler = () => problem(503, 'SERVICE_UNAVAILABLE');
    await expect(h.client.request('PUT', '/v1/meals/m1', { body: {} })).rejects.toBeInstanceOf(ApiError);
    expect(h.server.calls).toHaveLength(1);
  });
});

it("503 COACH_UNAVAILABLE is the coach's model, not an outage: the outage clock doesn't start", async () => {
  const h = harness();
  h.server.handler = () => problem(503, 'COACH_UNAVAILABLE', { quota_refunded: false });
  await expect(h.client.request('POST', '/v1/coach/messages', { body: {} })).rejects.toMatchObject({ code: 'COACH_UNAVAILABLE' });
  expect(h.events.serviceAvailable).not.toHaveBeenCalledWith(false);
  h.server.handler = () => problem(503, 'SERVICE_UNAVAILABLE');
  await expect(h.client.request('POST', '/v1/coach/messages', { body: {} })).rejects.toBeInstanceOf(ApiError);
  expect(h.events.serviceAvailable).toHaveBeenCalledWith(false);
});

it('426 raises Update required with the store link', async () => {
  const h = harness();
  h.server.handler = () => problem(426, 'UPGRADE_REQUIRED', { store_url: 'https://apps.example/c', min_version: '1.2.0' });
  await expect(h.client.get('/v1/me')).rejects.toMatchObject({ status: 426 });
  expect(h.events.upgradeRequired).toHaveBeenCalledWith({ store_url: 'https://apps.example/c', min_version: '1.2.0' });
  expect(h.server.calls).toHaveLength(1);
});

it('a timeout is a network error, so it is retried', async () => {
  const h = harness({
    fetch: (_url, init) => new Promise((_, reject) => init.signal?.addEventListener('abort', () => reject(new Error('aborted')))),
  });
  await expect(h.client.get('/v1/me', { timeoutMs: 5, maxAttempts: 2 })).rejects.toBeInstanceOf(NetworkError);
  expect(h.sleeps).toHaveLength(1);
});

it('a cold start with only the keychain refresh token restores the session on the first 401', async () => {
  const h = harness({}, [null, 'refresh-1']);
  h.server.handler = (call) => (h.server.authorized(call) ? json(200, { ok: true }) : problem(401, 'UNAUTHORIZED'));
  await expect(h.client.get('/v1/me')).resolves.toEqual({ ok: true });
  expect(h.server.refreshCalls).toBe(1);
  expect(h.server.calls[0]?.headers.authorization).toBeUndefined();
});

it('signed out entirely: a 401 is thrown without a refresh call', async () => {
  const h = harness({}, [null, null]);
  h.server.handler = () => problem(401, 'UNAUTHORIZED');
  await expect(h.client.get('/v1/me')).rejects.toMatchObject({ code: 'UNAUTHORIZED' });
  expect(h.server.refreshCalls).toBe(0);
  expect(h.events.signedOut).not.toHaveBeenCalled();
});

it("calls fetch unbound, as the browser's fetch requires (the web target)", async () => {
  // Like window.fetch: "Illegal invocation" when called as a method of another object.
  const strictFetch = jest.fn(function (this: unknown) {
    if (this !== undefined && this !== globalThis) throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
    return Promise.resolve(new Response('{"ok":true}', { status: 200 }));
  });
  const client = createApiClient({
    baseUrl: 'https://api.test',
    fetch: strictFetch as unknown as FetchLike,
    session: memorySession('access-1', 'refresh-1'),
    device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.0.0' }),
    events: { signedOut: jest.fn(), upgradeRequired: jest.fn(), serviceAvailable: () => undefined },
    sleep: async () => undefined,
  });
  await expect(client.get('/v1/meta/config')).resolves.toEqual({ ok: true });
  await expect(client.refresh()).resolves.toBeUndefined();
});

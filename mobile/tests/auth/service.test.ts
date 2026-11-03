/**
 * @jest-environment node
 */
// The auth service against a fake server with the backend's rules (prd/02 §4.4): what one
// register sends, the retried register, log-in failures that never sign anyone out, sign-out
// that clears everything even offline, and the rules the phone checks first.
import { createApiClient } from '@/api/client';
import { ApiError, NetworkError } from '@/api/errors';
import {
  type AuthDeps, ageOn, describeAuthError, logIn, parseBirthDate, register, requiredVersions, signOut,
} from '@/features/auth/service';

import { memorySession } from '../api/fakeServer';
import { AuthServer, LEGAL } from './authServer';

function setup(tokens: [string | null, string | null] = [null, null]) {
  const server = new AuthServer();
  const session = memorySession(...tokens);
  const signedOut = jest.fn();
  const client = createApiClient({
    baseUrl: 'https://api.test', fetch: server.fetch, session,
    device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.2.0' }),
    events: { signedOut, upgradeRequired: jest.fn(), serviceAvailable: () => undefined },
    sleep: async () => undefined,
  });
  const deps: AuthDeps = { client, device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.2.0' }), timeZone: () => 'Asia/Amman', locale: () => 'en-JO' };
  return { server, session, deps, signedOut, client };
}

const draft = { displayName: ' Lina ', email: ' lina@example.com ', password: 'olive tree morning', birthDate: '1994-03-14', consents: LEGAL };

describe('register', () => {
  it('sends everything in one call and keeps the session', async () => {
    const { server, session, deps } = setup();
    const userId = await register(deps, draft);
    const sent = server.calls.filter((c) => c.path === '/v1/auth/register');
    expect(sent).toHaveLength(1);
    expect(sent[0]?.body).toEqual({
      email: 'lina@example.com', password: 'olive tree morning', display_name: 'Lina', birth_date: '1994-03-14',
      consents: LEGAL, timezone: 'Asia/Amman', locale: 'en-JO',
      device: { id: 'device-1', platform: 'ios', app_version: '1.2.0' },
    });
    expect(userId).toBe('user-1');
    expect(await session.refreshToken()).toBeTruthy();
    expect(session.accessToken()).toContain('user-1');
  });

  it('a retry after a lost response logs in to the account the first attempt made', async () => {
    const { server, deps, session } = setup();
    server.loseNextRegisterResponse = true;
    await expect(register(deps, draft)).rejects.toBeInstanceOf(NetworkError);
    const userId = await register(deps, draft);
    expect(userId).toBe('user-1');
    expect(server.users.size).toBe(1);
    expect(server.calls.map((c) => c.path)).toEqual(['/v1/auth/register', '/v1/auth/register', '/v1/auth/login']);
    expect(await session.refreshToken()).toBeTruthy();
  });

  it("an email that is someone else's stays EMAIL_TAKEN", async () => {
    const { server, deps, session } = setup();
    server.addUser('lina@example.com', 'a different password');
    await expect(register(deps, draft)).rejects.toMatchObject({ code: 'EMAIL_TAKEN' });
    expect(await session.refreshToken()).toBeNull();
  });

  it('the server refuses outdated consents and under-18s, and neither signs in', async () => {
    const { deps, session } = setup();
    await expect(register(deps, { ...draft, consents: { ...LEGAL, terms: 'terms-2025-01' } })).rejects.toMatchObject({ code: 'VALIDATION_ERROR' });
    await expect(register(deps, { ...draft, birthDate: '2010-01-01' })).rejects.toMatchObject({ code: 'AGE_RESTRICTED' });
    expect(await session.refreshToken()).toBeNull();
  });
});

describe('log in', () => {
  it('a wrong password is INVALID_CREDENTIALS, with no refresh and no sign-out event', async () => {
    const { server, deps, signedOut } = setup();
    server.addUser('lina@example.com', 'olive tree morning');
    await expect(logIn(deps, 'lina@example.com', 'nope')).rejects.toMatchObject({ code: 'INVALID_CREDENTIALS' });
    expect(server.calls.map((c) => c.path)).toEqual(['/v1/auth/login']);
    expect(signedOut).not.toHaveBeenCalled();
    await expect(logIn(deps, ' lina@example.com', 'olive tree morning')).resolves.toBe('user-1');
  });
});

describe('sign out', () => {
  it('ends the server session, then clears the keychain, the offline data and the cache', async () => {
    const { server, deps, client, session } = setup();
    await register(deps, draft);
    const order: string[] = [];
    await signOut({
      client, queryClient: {} as never,
      clearCache: async () => { order.push('cache'); },
      stopOffline: async () => { order.push('offline'); },
    });
    expect(server.calls.at(-1)).toMatchObject({ method: 'POST', path: '/v1/auth/logout' });
    expect(await session.refreshToken()).toBeNull();
    expect(order).toEqual(['offline', 'cache']);
  });

  it('still clears everything on the phone when the server is unreachable', async () => {
    const { client, session } = setup(['access-x', 'refresh-x']);
    const offline = createApiClient({
      baseUrl: 'https://api.test', fetch: async () => { throw new TypeError('offline'); }, session,
      device: async () => ({ id: 'd', platform: 'ios', appVersion: '1' }),
      events: { signedOut: jest.fn(), upgradeRequired: jest.fn(), serviceAvailable: () => undefined }, sleep: async () => undefined,
    });
    const stopOffline = jest.fn(async () => undefined);
    const clearCache = jest.fn(async () => undefined);
    await signOut({ client: offline, queryClient: {} as never, clearCache, stopOffline });
    expect(await client.session.refreshToken()).toBeNull();
    expect(stopOffline).toHaveBeenCalled();
    expect(clearCache).toHaveBeenCalled();
  });
});

describe('rules checked on the phone', () => {
  it('counts age in whole years, birthday included', () => {
    expect(ageOn('2008-11-03', new Date(2026, 10, 3))).toBe(18);
    expect(ageOn('2008-11-04', new Date(2026, 10, 3))).toBe(17);
    expect(ageOn('2008-02-29', new Date(2026, 1, 28))).toBe(17);
    expect(ageOn('2008-02-29', new Date(2026, 2, 1))).toBe(18);
  });

  it('accepts only real dates in the past', () => {
    const today = new Date(2026, 10, 3);
    expect(parseBirthDate('14', '3', '1994', today)).toBe('1994-03-14');
    expect(parseBirthDate('31', '4', '1994', today)).toBeNull();
    expect(parseBirthDate('29', '2', '2023', today)).toBeNull();
    expect(parseBirthDate('29', '2', '2024', today)).toBe('2024-02-29');
    expect(parseBirthDate('1', '1', '2030', today)).toBeNull();
    expect(parseBirthDate('1', '1', '94', today)).toBeNull();
    expect(parseBirthDate('x', '1', '1994', today)).toBeNull();
    expect(parseBirthDate('1', '1', '1850', today)).toBeNull();
  });

  it('takes the consent versions from /meta/config, and needs all three', () => {
    expect(requiredVersions({ legal: { ...LEGAL, images_train: 'x' } })).toEqual(LEGAL);
    expect(requiredVersions({ legal: { terms: 'a', privacy: 'b' } })).toBeNull();
  });
});

describe('errors land where the user can act on them', () => {
  const api = (code: string, details = {}, retryAfter: number | null = null) =>
    new ApiError({ status: 400, code, message: code, details, requestId: 'r', retryAfter });

  it.each([
    [api('INVALID_CREDENTIALS'), { field: null, key: 'invalidCredentials' }],
    [api('EMAIL_TAKEN'), { field: 'email', key: 'emailTaken' }],
    [api('WEAK_PASSWORD', { rules_failed: ['too_common'] }), { field: 'password', key: 'passwordCommon' }],
    [api('WEAK_PASSWORD', { rules_failed: ['too_short'] }), { field: 'password', key: 'passwordShort' }],
    [api('AGE_RESTRICTED'), { field: 'birthDate', key: 'ageRestricted' }],
    [api('TOO_MANY_ATTEMPTS', {}, 125), { field: null, key: 'rateLimited', params: { minutes: 3 } }],
    [api('VALIDATION_ERROR', { fields: [{ field: 'consents.terms' }] }), { field: 'consents', key: 'consentsOutdated' }],
    [api('VALIDATION_ERROR', { fields: [{ field: 'email' }] }), { field: 'email', key: 'invalid.email' }],
    [new NetworkError('x'), { field: null, key: 'network' }],
    [new Error('x'), { field: null, key: 'generic' }],
  ])('%p', (error, expected) => {
    expect(describeAuthError(error)).toMatchObject(expected);
  });
});

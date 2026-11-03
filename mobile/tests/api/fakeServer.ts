// A scripted stand-in for `/v1`, with the server's real refresh rules (prd/02 §4.4, prd/01
// §3.5): each refresh token works once, and presenting a used one again is reuse, which revokes
// the family. Tests drive the real client against it.
import type { ClientDeps, ClientEvents, FetchLike } from '@/api/client';
import { createApiClient } from '@/api/client';
import type { SessionStore, Tokens } from '@/api/session';

export interface Call {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
}

export type Handler = (call: Call) => Response | Promise<Response>;

export function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json', ...headers },
  });
}

export function problem(status: number, code: string, details: Record<string, unknown> = {}, headers: Record<string, string> = {}) {
  return json(status, { error: { code, message: code, details, request_id: 'req-1' } }, headers);
}

export function memorySession(access: string | null, refresh: string | null): SessionStore & { cleared: number } {
  let a = access;
  let r = refresh;
  const store = {
    cleared: 0,
    accessToken: () => a,
    refreshToken: async () => r,
    async save(t: Tokens) { a = t.access_token; r = t.refresh_token; },
    async clear() { a = null; r = null; store.cleared += 1; },
  };
  return store;
}

/** The token rules: `access-N` is valid only while N is the latest generation. */
export class FakeServer {
  calls: Call[] = [];
  refreshCalls = 0;
  generation = 1;
  private used = new Set<string>();
  revoked = false;
  handler: Handler = () => json(200, {});

  readonly fetch: FetchLike = async (url, init) => {
    const u = new URL(url);
    const headers = Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>).map(([k, v]) => [k.toLowerCase(), v]));
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body;
    const call = { method: init.method ?? 'GET', path: u.pathname + u.search, headers, body };
    this.calls.push(call);
    await Promise.resolve(); // let concurrent requests interleave like real ones
    if (u.pathname === '/v1/auth/refresh') return this.refresh(body as { refresh_token: string });
    return this.handler(call);
  };

  private refresh(body: { refresh_token: string }): Response {
    this.refreshCalls += 1;
    const token = body.refresh_token;
    if (this.revoked) return problem(401, 'REFRESH_TOKEN_INVALID');
    if (this.used.has(token)) {
      this.revoked = true; // reuse detected: the whole family dies
      return problem(401, 'REFRESH_TOKEN_REUSED');
    }
    if (token !== `refresh-${this.generation}`) return problem(401, 'REFRESH_TOKEN_INVALID');
    this.used.add(token);
    this.generation += 1;
    return json(200, {
      access_token: `access-${this.generation}`, refresh_token: `refresh-${this.generation}`,
      access_expires_at: '2026-11-03T12:15:00Z', user_id: 'u',
    });
  }

  /** True when the request's access token is the current one. */
  authorized(call: Call): boolean {
    return call.headers.authorization === `Bearer access-${this.generation}`;
  }
}

export interface Harness {
  server: FakeServer;
  session: ReturnType<typeof memorySession>;
  events: ClientEvents & { signedOut: jest.Mock; upgradeRequired: jest.Mock; serviceAvailable: jest.Mock };
  sleeps: number[];
  client: ReturnType<typeof createApiClient>;
}

export function harness(overrides: Partial<ClientDeps> = {}, tokens: [string | null, string | null] = ['access-1', 'refresh-1']): Harness {
  const server = new FakeServer();
  const session = memorySession(...tokens);
  const events = { signedOut: jest.fn(), upgradeRequired: jest.fn(), serviceAvailable: jest.fn() };
  const sleeps: number[] = [];
  const client = createApiClient({
    baseUrl: 'https://api.test',
    fetch: server.fetch,
    session,
    device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.0.0' }),
    events,
    sleep: async (ms) => { sleeps.push(ms); },
    random: () => 0.5,
    ...overrides,
  });
  return { server, session, events, sleeps, client };
}

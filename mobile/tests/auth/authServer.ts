// A fake `/v1` for sign-up and log-in with the backend's rules (prd/02 §4.4,
// app/identity/service.py): the three required consents at the current document versions, 18 and
// over, passwords of 10+ characters, EMAIL_TAKEN for a second register, one message for a wrong
// email or password. It records every call so tests can count what was sent.
import type { FetchLike } from '@/api/client';

import { json, problem } from '../api/fakeServer';

export const LEGAL = { terms: 'terms-2026-11', privacy: 'privacy-2026-11', health_data: 'health-2026-11' };

interface User { id: string; email: string; password: string; name: string }

export class AuthServer {
  users = new Map<string, User>();
  calls: { method: string; path: string; body: Record<string, unknown> | undefined; auth: string | undefined }[] = [];
  /** Answer the next register like a lost response would leave it: the account exists. */
  loseNextRegisterResponse = false;
  private n = 0;

  constructor(readonly today = new Date(2026, 10, 3)) {}

  addUser(email: string, password: string, name = 'Someone'): void {
    this.users.set(email.toLowerCase(), { id: `user-${this.users.size + 1}`, email, password, name });
  }

  private session(user: User) {
    this.n += 1;
    return { access_token: `access-${user.id}-${this.n}`, refresh_token: `refresh-${this.n}`, access_expires_at: '2026-11-03T13:00:00Z', user_id: user.id };
  }

  readonly fetch: FetchLike = async (url, init) => {
    const path = new URL(url).pathname;
    const method = init.method ?? 'GET';
    const body = typeof init.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
    const auth = (init.headers as Record<string, string>).Authorization;
    this.calls.push({ method, path, body, auth });
    return this.handle(method, path, body ?? {}, auth);
  };

  private handle(method: string, path: string, body: Record<string, unknown>, auth: string | undefined): Response {
    if (method === 'GET' && path === '/v1/meta/config') {
      return json(200, { legal: LEGAL, features: {}, plan_limits: {}, support_email: 'support@carefity.app',
        latest_version: { ios: '1.0.0', android: '1.0.0' }, min_supported_version: { ios: '1.0.0', android: '1.0.0' },
        store_urls: { ios: '', android: '' } });
    }
    if (method === 'POST' && path === '/v1/auth/register') return this.register(body);
    if (method === 'POST' && path === '/v1/auth/login') {
      const user = this.users.get(String(body.email).toLowerCase());
      if (!user || user.password !== body.password) return problem(401, 'INVALID_CREDENTIALS');
      return json(200, this.session(user));
    }
    if (method === 'POST' && path === '/v1/auth/logout') return auth ? new Response(null, { status: 204 }) : problem(401, 'UNAUTHORIZED');
    if (method === 'POST' && path === '/v1/auth/password/forgot') return new Response(null, { status: 202 });
    if (method === 'GET' && path === '/v1/me') {
      const user = [...this.users.values()].find((u) => auth?.includes(u.id));
      return user ? json(200, { user: { display_name: user.name, email: user.email }, consents: {} }) : problem(401, 'TOKEN_EXPIRED');
    }
    return problem(404, 'NOT_FOUND');
  }

  private register(body: Record<string, unknown>): Response {
    const consents = (body.consents ?? {}) as Record<string, string>;
    const wrong = Object.entries(LEGAL).filter(([p, v]) => consents[p] !== v).map(([p]) => ({ field: `consents.${p}` }));
    if (wrong.length) return problem(422, 'VALIDATION_ERROR', { fields: wrong });
    if (String(body.password).length < 10) return problem(422, 'WEAK_PASSWORD', { rules_failed: ['too_short'] });
    const [y, m, d] = String(body.birth_date).split('-').map(Number) as [number, number, number];
    const t = this.today;
    const age = t.getFullYear() - y - (t.getMonth() + 1 < m || (t.getMonth() + 1 === m && t.getDate() < d) ? 1 : 0);
    if (age < 18) return problem(403, 'AGE_RESTRICTED');
    const email = String(body.email).toLowerCase();
    if (this.users.has(email)) return problem(409, 'EMAIL_TAKEN');
    this.addUser(String(body.email), String(body.password), String(body.display_name));
    const session = this.session(this.users.get(email)!);
    if (this.loseNextRegisterResponse) {
      this.loseNextRegisterResponse = false;
      throw new TypeError('Network request failed (response lost)');
    }
    return json(201, session);
  }
}

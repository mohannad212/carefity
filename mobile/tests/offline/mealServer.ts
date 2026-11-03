// A fake `/v1` for meals with the backend's rules (prd/02 §5.7, §7.2, prd/01 §2.2), and a fault
// injector, so the outbox runs against the same promises the real server makes:
// - idempotency: same key + same request replays (re-reading the meal); same key + another
//   request is 422 IDEMPOTENCY_KEY_REUSED; 4xx are stored and replayed; a 5xx forgets the key;
// - versions: `row_version: null` creates (409 if it exists), a number must match (409 with
//   `details.current` otherwise), and every replace adds 1;
// - client ids: version 7, made between 30 days ago and 5 minutes ahead of server time.
import { DatabaseSync } from 'node:sqlite';

import type { FetchLike } from '@/api/client';
import { createApiClient } from '@/api/client';
import { idTime } from '@/api/ids';
import { type SqlDb, migrate, serialized } from '@/offline/db';

import { json, memorySession, problem } from '../api/fakeServer';

export async function memoryDb(): Promise<SqlDb> {
  const d = new DatabaseSync(':memory:');
  const db = serialized({
    exec: async (sql) => { d.exec(sql); },
    run: async (sql, params = []) => Number(d.prepare(sql).run(...params).changes),
    all: async <T>(sql: string, params: (string | number | null)[] = []) => d.prepare(sql).all(...params) as T[],
  });
  await migrate(db);
  return db;
}

export type Fault = 'none' | 'drop-before' | 'drop-after' | '503';

interface StoredMeal {
  id: string;
  row_version: number;
  local_date: string;
  note: string | null;
  occurred_at: string;
  updated: number;
}

interface KeyRecord {
  fingerprint: string;
  status: number;
  body: unknown;
  done: boolean;
}

export class MealServer {
  meals = new Map<string, StoredMeal>();
  tombstones: { entity: string; id: string; deleted_at: string }[] = [];
  keys = new Map<string, KeyRecord>();
  creates = new Map<string, number>();
  executed = 0;
  inFlight = 0;
  maxInFlight = 0;
  fault: (method: string, path: string) => Fault = () => 'none';
  delayMs = 0;
  /** The server's clock, which may differ from the phone's. */
  serverNow: () => number = () => Date.now();
  calls: { method: string; path: string; key: string | undefined; body: unknown }[] = [];

  /** Another device's edit: bump the version and change the note. */
  editElsewhere(id: string, note: string): void {
    const m = this.meals.get(id)!;
    this.meals.set(id, { ...m, note, row_version: m.row_version + 1, updated: this.serverNow() });
  }

  out(m: StoredMeal) {
    return { id: m.id, row_version: m.row_version, local_date: m.local_date, note: m.note, occurred_at: m.occurred_at,
             meal_type: 'lunch', source: 'search', item_count: 0, items: [], totals: {} };
  }

  readonly fetch: FetchLike = async (url, init) => {
    const u = new URL(url);
    const method = init.method ?? 'GET';
    const headers = init.headers as Record<string, string>;
    const key = headers['Idempotency-Key'];
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;
    this.calls.push({ method, path: u.pathname, key, body });
    const fault = method === 'GET' ? 'none' : this.fault(method, u.pathname);
    if (fault === 'drop-before') throw new TypeError('Network request failed');
    this.inFlight += 1;
    this.maxInFlight = Math.max(this.maxInFlight, this.inFlight);
    try {
      await new Promise((r) => setTimeout(r, this.delayMs));
      if (fault === '503') return problem(503, 'SERVICE_UNAVAILABLE');
      const res = this.handle(method, u, key, body);
      if (fault === 'drop-after') throw new TypeError('Network request failed (response lost)');
      return res;
    } finally {
      this.inFlight -= 1;
    }
  };

  private handle(method: string, u: URL, key: string | undefined, body: unknown): Response {
    if (method === 'GET' && u.pathname === '/v1/sync/changes') return this.changes();
    const id = u.pathname.split('/').pop()!;
    const fingerprint = `${method} ${u.pathname} ${JSON.stringify(body ?? null)}`;
    if (!key) return problem(400, 'IDEMPOTENCY_KEY_REQUIRED');
    const seen = this.keys.get(key);
    if (seen) {
      if (seen.fingerprint !== fingerprint) return problem(422, 'IDEMPOTENCY_KEY_REUSED');
      if (!seen.done) return problem(409, 'IDEMPOTENCY_IN_PROGRESS', {}, { 'Retry-After': '2' });
      // A replay: entities are re-read, not stored (prd/02 §7.2).
      if (seen.status >= 400) return json(seen.status, seen.body);
      const m = this.meals.get(id);
      return seen.status === 204 || !m ? new Response(null, { status: seen.status }) : json(seen.status, { meal: this.out(m), day_summary: {} });
    }
    const [status, out] = method === 'PUT' ? this.put(id, body as Record<string, unknown>) : this.del(id);
    this.keys.set(key, { fingerprint, status, body: status >= 400 ? out : null, done: true });
    return status === 204 ? new Response(null, { status }) : json(status, out);
  }

  private put(id: string, body: Record<string, unknown>): [number, unknown] {
    const age = this.serverNow() - idTime(id);
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-7/.test(id) || age > 30 * 86400_000 || age < -5 * 60_000) {
      return [422, { error: { code: 'INVALID_CLIENT_ID', message: 'bad id', details: {}, request_id: null } }];
    }
    this.executed += 1;
    const existing = this.meals.get(id);
    const version = (body.row_version ?? null) as number | null;
    const conflict = () => [409, { error: { code: 'VERSION_CONFLICT', message: 'conflict', details: { current: this.out(existing!) }, request_id: null } }] as [number, unknown];
    if (version === null && existing) return conflict();
    if (version !== null && (!existing || existing.row_version !== version)) {
      if (!existing) return [404, { error: { code: 'NOT_FOUND', message: 'gone', details: {}, request_id: null } }];
      return conflict();
    }
    const occurred = body.occurred_at as string;
    const meal: StoredMeal = { id, row_version: (existing?.row_version ?? 0) + 1, local_date: occurred.slice(0, 10),
                               note: (body.note ?? null) as string | null, occurred_at: occurred, updated: this.serverNow() };
    if (!existing) this.creates.set(id, (this.creates.get(id) ?? 0) + 1);
    this.meals.set(id, meal);
    return [existing ? 200 : 201, { meal: this.out(meal), day_summary: {} }];
  }

  private del(id: string): [number, unknown] {
    this.executed += 1;
    if (!this.meals.has(id)) return [404, { error: { code: 'NOT_FOUND', message: 'gone', details: {}, request_id: null } }];
    this.meals.delete(id);
    this.tombstones.push({ entity: 'meal', id, deleted_at: new Date(this.serverNow()).toISOString() });
    return [204, null];
  }

  pages: { meals: unknown[]; deleted: unknown[]; has_more: boolean }[] | null = null;

  private changes(): Response {
    const page = this.pages?.shift() ?? { meals: [...this.meals.values()].map((m) => this.out(m)), deleted: this.tombstones, has_more: false };
    return json(200, { ...page, workouts: [], weights: [], next_cursor: `cursor-${this.calls.length}` });
  }
}

export function mealClient(server: MealServer) {
  return createApiClient({
    baseUrl: 'https://api.test',
    fetch: server.fetch,
    session: memorySession('access-1', 'refresh-1'),
    device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.0.0' }),
    events: { signedOut: jest.fn(), upgradeRequired: jest.fn(), serviceAvailable: () => undefined },
    sleep: async () => undefined,
  });
}

/** A deterministic random source (mulberry32), so a failing run can be replayed. */
export function seeded(seed: number): () => number {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// The outbox (prd/08 §7, prd/02 §7): every offline-capable write is queued here first and sent
// when it can be, so a meal logged on a plane is never lost and a retried upload is never
// saved twice.
//
// - **One key per operation.** `op_id` is the `Idempotency-Key` of every attempt, so a retry
//   after a lost response replays the first result instead of writing again.
// - **Order:** operations on the same entity run strictly in order; different entities run in
//   parallel, up to 3 at a time.
// - **Collapsing:** a newer `PUT` replaces a waiting `PUT` for the same entity that was never
//   sent (it keeps its `op_id`: no request ever carried it). One that was sent may already have
//   reached the server, so the newer one queues behind it instead; changing the body under a
//   used key would be `IDEMPOTENCY_KEY_REUSED`. A `DELETE` removes waiting `PUT`s, and if the
//   entity never reached the server at all, there is nothing left to send.
// - **Versions:** a `PUT` carries the `row_version` it was edited from, captured when it is
//   queued, so an edit made on top of an older copy conflicts instead of silently overwriting
//   another device's change. When a `PUT` succeeds, the queued edits that were built on top of
//   it move up to the new version.
// - **Failures:** network errors retry for 30 days; 5xx, 429 and `IDEMPOTENCY_IN_PROGRESS` for
//   10 minutes of failing; backoff 1–60 s with jitter, after `Retry-After`. `409
//   VERSION_CONFLICT` waits for the user (Keep mine / Use theirs). Any other 4xx is `failed`.
//   Operations older than 30 days are `failed`; after 25 days the app warns.
import type { ApiClient, Method } from '@/api/client';
import { ApiError, NetworkError, SIGN_OUT_CODES, backoffMs, isRetryable } from '@/api/errors';
import { newId } from '@/api/ids';

import type { SqlDb } from './db';

export type Entity = 'meal' | 'workout' | 'weight' | 'recognition' | 'inbody';
export type OpState = 'pending' | 'in_flight' | 'failed' | 'conflict';

export interface OutboxOp {
  op_id: string;
  seq: number;
  entity: Entity;
  entity_id: string;
  method: Method;
  path: string;
  body: string | null;
  created_at: string;
  attempts: number;
  next_attempt_at: string;
  state: OpState;
  last_error: string | null;
  failing_since: string | null;
}

export interface OpError {
  code: string;
  message: string;
  status?: number;
  /** For a conflict: the server's copy (`details.current`). */
  current?: ServerCopy;
}

/** The fields of a synced entity the outbox reads: its id, version and day. */
export interface ServerCopy {
  id: string;
  row_version: number;
  local_date?: string | null;
  [field: string]: unknown;
}

export interface EnqueueInput {
  entity: Entity;
  entityId: string;
  method: Method;
  path: string;
  body?: Record<string, unknown>;
}

export interface OutboxEvents {
  applied?(op: OutboxOp, response: unknown): void;
  conflict?(op: OutboxOp, error: OpError): void;
  failed?(op: OutboxOp, error: OpError): void;
}

export interface SyncHealth {
  pending: number;
  conflicts: number;
  failed: number;
  oldestPendingAt: string | null;
  /** Some entries are over 25 days old: "Connect to the internet to keep them." */
  warnUnsynced: boolean;
}

export const PARALLEL = 3;
export const EXPIRE_AFTER_MS = 30 * 24 * 60 * 60 * 1000;
export const WARN_AFTER_MS = 25 * 24 * 60 * 60 * 1000;
export const SERVER_ERROR_WINDOW_MS = 10 * 60 * 1000;

/** Entities whose `PUT` carries a `row_version` (prd/02 §5.7). */
const VERSIONED: ReadonlySet<Entity> = new Set(['meal', 'workout', 'weight']);
/** States that hold back later operations on the same entity. */
const BLOCKING = "('pending', 'in_flight', 'conflict')";

const iso = (ms: number) => new Date(ms).toISOString();

/** The entity copy inside a write's response: `PUT /meals` answers `{meal, day_summary}`. */
export function serverCopy(entity: Entity, response: unknown): ServerCopy | null {
  const r = response as Record<string, unknown> | null | undefined;
  const copy = (r?.[entity] ?? null) as ServerCopy | null;
  return copy && typeof copy.id === 'string' && typeof copy.row_version === 'number' ? copy : null;
}

export async function upsertCopy(tx: SqlDb, entity: string, copy: ServerCopy, onlyIfNewer = false): Promise<void> {
  await tx.run(
    `INSERT INTO entity_cache (entity, id, row_version, local_date, data) VALUES (?, ?, ?, ?, ?)
     ON CONFLICT (entity, id) DO UPDATE SET row_version = excluded.row_version,
       local_date = excluded.local_date, data = excluded.data
     ${onlyIfNewer ? 'WHERE excluded.row_version > entity_cache.row_version' : ''}`,
    [entity, copy.id, copy.row_version, copy.local_date ?? null, JSON.stringify(copy)],
  );
}

export interface OutboxDeps {
  db: SqlDb;
  client: ApiClient;
  now?: () => number;
  random?: () => number;
  events?: OutboxEvents;
  /** Called after every local write, so the engine can flush right away. */
  onEnqueued?: () => void;
}

export class Outbox {
  private readonly db: SqlDb;
  private readonly client: ApiClient;
  private readonly now: () => number;
  private readonly random: () => number;
  private readonly events: OutboxEvents;
  private readonly onEnqueued: () => void;
  private flushing: Promise<void> | null = null;
  private again = false;

  constructor(deps: OutboxDeps) {
    this.db = deps.db;
    this.client = deps.client;
    this.now = deps.now ?? Date.now;
    this.random = deps.random ?? Math.random;
    this.events = deps.events ?? {};
    this.onEnqueued = deps.onEnqueued ?? (() => undefined);
  }

  /** Queue a write. Returns its `op_id`, or null when a DELETE cancelled a write never sent. */
  async enqueue(input: EnqueueInput): Promise<string | null> {
    const opId = await this.db.transaction(async (tx) => {
      const ops = await tx.all<OutboxOp>(
        `SELECT * FROM outbox WHERE entity = ? AND entity_id = ? AND state IN ${BLOCKING} ORDER BY seq`,
        [input.entity, input.entityId],
      );
      if (input.method === 'PUT') return this.enqueuePut(tx, input, ops);
      if (input.method === 'DELETE') return this.enqueueDelete(tx, input, ops);
      return this.insert(tx, input, input.body ?? null);
    });
    this.onEnqueued();
    return opId;
  }

  private async enqueuePut(tx: SqlDb, input: EnqueueInput, ops: OutboxOp[]): Promise<string> {
    const body: Record<string, unknown> = { ...(input.body ?? {}) };
    if (VERSIONED.has(input.entity)) body.row_version = await this.baseVersion(tx, input, ops);
    const last = ops[ops.length - 1];
    if (last && last.method === 'PUT' && last.state === 'pending' && last.attempts === 0) {
      await tx.run('UPDATE outbox SET body = ? WHERE op_id = ?', [JSON.stringify(body), last.op_id]);
      return last.op_id;
    }
    return this.insert(tx, input, body);
  }

  /** The version this edit is based on: that of the queued write before it, or the server copy. */
  private async baseVersion(tx: SqlDb, input: EnqueueInput, ops: OutboxOp[]): Promise<number | null> {
    for (let i = ops.length - 1; i >= 0; i -= 1) {
      const op = ops[i]!;
      if (op.method === 'PUT' && op.body) return (JSON.parse(op.body) as { row_version?: number | null }).row_version ?? null;
    }
    const cached = await tx.first<{ row_version: number }>(
      'SELECT row_version FROM entity_cache WHERE entity = ? AND id = ?', [input.entity, input.entityId],
    );
    return cached?.row_version ?? null;
  }

  private async enqueueDelete(tx: SqlDb, input: EnqueueInput, ops: OutboxOp[]): Promise<string | null> {
    const unsent = ops.filter((op) => op.method === 'PUT' && op.state === 'pending' && op.attempts === 0);
    for (const op of unsent) await tx.run('DELETE FROM outbox WHERE op_id = ?', [op.op_id]);
    const others = ops.length - unsent.length;
    const cached = await tx.first('SELECT 1 AS x FROM entity_cache WHERE entity = ? AND id = ?', [input.entity, input.entityId]);
    if (others === 0 && !cached) return null; // it never reached the server: nothing to delete
    return this.insert(tx, input, null);
  }

  private async insert(tx: SqlDb, input: EnqueueInput, body: Record<string, unknown> | null): Promise<string> {
    const opId = newId(this.now());
    const at = iso(this.now());
    await tx.run(
      `INSERT INTO outbox (op_id, seq, entity, entity_id, method, path, body, created_at, next_attempt_at)
       VALUES (?, (SELECT COALESCE(MAX(seq), 0) + 1 FROM outbox), ?, ?, ?, ?, ?, ?, ?)`,
      [opId, input.entity, input.entityId, input.method, input.path, body ? JSON.stringify(body) : null, at, at],
    );
    return opId;
  }

  /**
   * Send everything that is ready. A call during a run joins it, and the run goes round once
   * more, so a write queued just after its last look at the table isn't left behind.
   */
  flush(): Promise<void> {
    if (this.flushing) {
      this.again = true;
      return this.flushing;
    }
    this.flushing = (async () => {
      do {
        this.again = false;
        await this.flushAll();
      } while (this.again);
    })().finally(() => {
      this.flushing = null;
    });
    return this.flushing;
  }

  private async flushAll(): Promise<void> {
    await this.expire();
    for (;;) {
      const heads = await this.db.all<OutboxOp>(
        `SELECT * FROM outbox o WHERE o.state = 'pending' AND o.next_attempt_at <= ?
           AND NOT EXISTS (SELECT 1 FROM outbox p WHERE p.entity = o.entity AND p.entity_id = o.entity_id
                           AND p.seq < o.seq AND p.state IN ${BLOCKING})
         ORDER BY o.seq LIMIT ${PARALLEL}`,
        [iso(this.now())],
      );
      if (heads.length === 0) return;
      for (const op of heads) await this.db.run("UPDATE outbox SET state = 'in_flight' WHERE op_id = ?", [op.op_id]);
      const outcomes = await Promise.all(heads.map((op) => this.send(op)));
      if (outcomes.includes('stop')) return;
    }
  }

  private async send(op: OutboxOp): Promise<'ok' | 'stop'> {
    let response: unknown;
    try {
      response = await this.client.request(op.method, op.path, {
        body: op.body ? JSON.parse(op.body) : undefined,
        idempotencyKey: op.op_id,
        maxAttempts: 1,
        timeoutMs: op.entity === 'recognition' || op.entity === 'inbody' ? 30_000 : 20_000,
      });
    } catch (error) {
      return this.failure(op, error);
    }
    await this.applied(op, response);
    return 'ok';
  }

  private async applied(op: OutboxOp, response: unknown): Promise<void> {
    await this.db.transaction(async (tx) => {
      await tx.run('DELETE FROM outbox WHERE op_id = ?', [op.op_id]);
      if (op.method === 'DELETE') {
        await tx.run('DELETE FROM entity_cache WHERE entity = ? AND id = ?', [op.entity, op.entity_id]);
        return;
      }
      const copy = serverCopy(op.entity, response);
      if (!copy) return;
      await upsertCopy(tx, op.entity, copy);
      if (op.method === 'PUT' && op.body) {
        const sentBase = (JSON.parse(op.body) as { row_version?: number | null }).row_version ?? null;
        await this.rebase(tx, op, sentBase, copy.row_version);
      }
    });
    this.events.applied?.(op, response);
  }

  /** Queued edits built on `from` (this device's own last write) now build on `to`. */
  private async rebase(tx: SqlDb, op: Pick<OutboxOp, 'entity' | 'entity_id' | 'seq'>, from: number | null, to: number): Promise<void> {
    const later = await tx.all<OutboxOp>(
      `SELECT * FROM outbox WHERE entity = ? AND entity_id = ? AND method = 'PUT' AND seq > ? AND state IN ${BLOCKING}`,
      [op.entity, op.entity_id, op.seq],
    );
    for (const next of later) {
      const body = JSON.parse(next.body ?? '{}') as Record<string, unknown>;
      if ((body.row_version ?? null) !== from) continue;
      body.row_version = to;
      await tx.run('UPDATE outbox SET body = ? WHERE op_id = ?', [JSON.stringify(body), next.op_id]);
    }
  }

  private async failure(op: OutboxOp, error: unknown): Promise<'ok' | 'stop'> {
    const now = this.now();
    if (error instanceof ApiError) {
      if (op.method === 'DELETE' && error.status === 404) {
        await this.applied(op, undefined); // already gone, which is what was asked
        return 'ok';
      }
      if (error.code === 'VERSION_CONFLICT') {
        const info: OpError = { code: error.code, message: error.message, status: 409,
                                current: error.details.current as ServerCopy | undefined };
        await this.db.run("UPDATE outbox SET state = 'conflict', last_error = ? WHERE op_id = ?", [JSON.stringify(info), op.op_id]);
        this.events.conflict?.({ ...op, state: 'conflict' }, info);
        return 'ok';
      }
      // Signed out, or the app is too old: stop, keep everything for later.
      if (error.status === 426 || error.status === 401 || SIGN_OUT_CODES.has(error.code)) {
        await this.db.run("UPDATE outbox SET state = 'pending' WHERE op_id = ?", [op.op_id]);
        return 'stop';
      }
    }
    if (isRetryable(error)) {
      const serverError = error instanceof ApiError;
      const since = serverError ? (op.failing_since ?? iso(now)) : null;
      if (since && now - Date.parse(since) > SERVER_ERROR_WINDOW_MS) return this.fail(op, describe(error));
      const attempts = op.attempts + 1;
      const wait = backoffMs(attempts, error instanceof ApiError ? error.retryAfter : null, this.random);
      await this.db.run(
        "UPDATE outbox SET state = 'pending', attempts = ?, next_attempt_at = ?, failing_since = ?, last_error = ? WHERE op_id = ?",
        [attempts, iso(now + wait), since, JSON.stringify(describe(error)), op.op_id],
      );
      return 'ok';
    }
    return this.fail(op, describe(error));
  }

  private async fail(op: OutboxOp, info: OpError): Promise<'ok'> {
    await this.db.run("UPDATE outbox SET state = 'failed', last_error = ? WHERE op_id = ?", [JSON.stringify(info), op.op_id]);
    this.events.failed?.({ ...op, state: 'failed' }, info);
    return 'ok';
  }

  /** Operations older than 30 days fail; the entries stay visible as "not synced". */
  async expire(): Promise<void> {
    const cutoff = iso(this.now() - EXPIRE_AFTER_MS);
    const old = await this.db.all<OutboxOp>("SELECT * FROM outbox WHERE state = 'pending' AND created_at < ?", [cutoff]);
    for (const op of old) await this.fail(op, { code: 'EXPIRED', message: 'Not synced within 30 days' });
  }

  /** "Keep mine": re-send my version on top of the server's, under a new key. */
  async keepMine(opId: string): Promise<void> {
    await this.db.transaction(async (tx) => {
      const op = await tx.first<OutboxOp>("SELECT * FROM outbox WHERE op_id = ? AND state = 'conflict'", [opId]);
      const current = op?.last_error ? (JSON.parse(op.last_error) as OpError).current : undefined;
      if (!op || !current) return;
      const body = JSON.parse(op.body ?? '{}') as Record<string, unknown>;
      const from = (body.row_version ?? null) as number | null;
      body.row_version = current.row_version;
      // The old key's 409 is stored on the server and would be replayed: this is a new operation.
      await tx.run(
        `UPDATE outbox SET op_id = ?, body = ?, state = 'pending', attempts = 0, next_attempt_at = ?,
           failing_since = NULL, last_error = NULL WHERE op_id = ?`,
        [newId(this.now()), JSON.stringify(body), iso(this.now()), opId],
      );
      await upsertCopy(tx, op.entity, current, true);
      await this.rebase(tx, op, from, current.row_version);
    });
    this.onEnqueued();
  }

  /** "Use theirs": take the server's copy and drop my queued changes to that entity. */
  async useTheirs(opId: string): Promise<ServerCopy | null> {
    return this.db.transaction(async (tx) => {
      const op = await tx.first<OutboxOp>("SELECT * FROM outbox WHERE op_id = ? AND state = 'conflict'", [opId]);
      const current = op?.last_error ? (JSON.parse(op.last_error) as OpError).current : undefined;
      if (!op || !current) return null;
      await upsertCopy(tx, op.entity, current);
      await tx.run('DELETE FROM outbox WHERE entity = ? AND entity_id = ?', [op.entity, op.entity_id]);
      return current;
    });
  }

  /** Operations interrupted by the app being killed go back to the queue (call at start-up). */
  async recover(): Promise<void> {
    await this.db.run("UPDATE outbox SET state = 'pending' WHERE state = 'in_flight'");
  }

  /** The network is back or the app is in front: retry network failures now, not after backoff. */
  async wake(): Promise<void> {
    await this.db.run("UPDATE outbox SET next_attempt_at = ? WHERE state = 'pending' AND failing_since IS NULL", [iso(this.now())]);
  }

  async health(): Promise<SyncHealth> {
    const rows = await this.db.all<{ state: OpState; n: number; oldest: string | null }>(
      'SELECT state, COUNT(*) AS n, MIN(created_at) AS oldest FROM outbox GROUP BY state',
    );
    const by = (s: OpState) => rows.find((r) => r.state === s);
    const pendingOldest = [by('pending')?.oldest, by('in_flight')?.oldest].filter((x): x is string => !!x).sort()[0] ?? null;
    return {
      pending: (by('pending')?.n ?? 0) + (by('in_flight')?.n ?? 0),
      conflicts: by('conflict')?.n ?? 0,
      failed: by('failed')?.n ?? 0,
      oldestPendingAt: pendingOldest,
      warnUnsynced: pendingOldest != null && this.now() - Date.parse(pendingOldest) > WARN_AFTER_MS,
    };
  }

  /** Everything queued for one kind of entity, oldest first (the "not synced" overlay). */
  ops(entity: Entity): Promise<OutboxOp[]> {
    return this.db.all<OutboxOp>('SELECT * FROM outbox WHERE entity = ? ORDER BY seq', [entity]);
  }

  /** Sign-out: nothing of this account stays on the phone (prd/08 §4.6). */
  async clear(): Promise<void> {
    await this.db.transaction(async (tx) => {
      await tx.exec('DELETE FROM outbox; DELETE FROM entity_cache; DELETE FROM kv; DELETE FROM meal_preview;');
    });
  }
}

function describe(error: unknown): OpError {
  if (error instanceof ApiError) return { code: error.code, message: error.message, status: error.status };
  if (error instanceof NetworkError) return { code: 'NETWORK', message: error.message };
  return { code: 'UNKNOWN', message: error instanceof Error ? error.message : String(error) };
}

// Pulling changes and deciding when to sync (prd/08 §7, prd/02 §5.14).
//
// - **Pull:** `GET /sync/changes` from the stored cursor, page by page, merging by `id` and
//   keeping the higher `row_version`; deletions remove the local copy. It runs after every
//   flush and on every return to the foreground. Queued local edits are not touched: an edit
//   made on top of an older copy conflicts when it is sent, and the user chooses.
// - **When:** the app returns to the foreground, the network comes back, right after a local
//   write, and every 15 minutes while the app is open.
import type { ApiClient } from '@/api/client';
import type { SyncChanges } from '@/api/endpoints';

import type { SqlDb } from './db';
import { type Outbox, type ServerCopy, upsertCopy } from './outbox';

export const CURSOR_KEY = 'sync.cursor';
export const SYNC_INTERVAL_MS = 15 * 60 * 1000;
const MAX_PAGES = 100;

const ENTITY_LISTS = [['meal', 'meals'], ['workout', 'workouts'], ['weight', 'weights']] as const;

export interface PullResult {
  upserted: number;
  deleted: number;
}

export async function pullChanges(db: SqlDb, client: ApiClient): Promise<PullResult> {
  const result = { upserted: 0, deleted: 0 };
  let cursor = (await db.first<{ value: string }>('SELECT value FROM kv WHERE key = ?', [CURSOR_KEY]))?.value ?? null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const changes = await client.get<SyncChanges>('/v1/sync/changes', { query: { cursor, limit: 200 } });
    await db.transaction(async (tx) => {
      for (const [entity, list] of ENTITY_LISTS) {
        for (const row of changes[list] as unknown as ServerCopy[]) {
          if (typeof row.id !== 'string' || typeof row.row_version !== 'number') continue;
          await upsertCopy(tx, entity, row, true);
          result.upserted += 1;
        }
      }
      for (const gone of changes.deleted) {
        result.deleted += await tx.run('DELETE FROM entity_cache WHERE entity = ? AND id = ?', [gone.entity, gone.id]);
      }
      // The cursor moves in the same transaction as the rows it covers.
      await tx.run('INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
                   [CURSOR_KEY, changes.next_cursor]);
    });
    cursor = changes.next_cursor;
    if (!changes.has_more) break;
  }
  return result;
}

/** The event sources that start a sync; injected so the tests can fire them. */
export interface SyncSignals {
  onForeground(listener: (active: boolean) => void): () => void;
  onConnectivity(listener: (online: boolean) => void): () => void;
  setInterval(fn: () => void, ms: number): unknown;
  clearInterval(handle: unknown): void;
}

export class SyncEngine {
  private running: Promise<void> | null = null;
  private stopFns: (() => void)[] = [];
  private timer: unknown = null;

  constructor(
    private readonly outbox: Outbox,
    private readonly pull: () => Promise<unknown>,
    private readonly onError: (error: unknown) => void = () => undefined,
  ) {}

  /** Flush, then pull. Concurrent calls share one run. */
  syncNow(): Promise<void> {
    this.running ??= (async () => {
      try {
        await this.outbox.flush();
        await this.pull();
      } catch (error) {
        this.onError(error); // offline, or signed out: the next trigger tries again
      }
    })().finally(() => {
      this.running = null;
    });
    return this.running;
  }

  /** After a local write: send it now, pulling is not needed. */
  kick(): void {
    this.outbox.flush().catch(this.onError);
  }

  start(signals: SyncSignals): void {
    const tick = () => void this.syncNow();
    const startTimer = () => {
      if (this.timer == null) this.timer = signals.setInterval(tick, SYNC_INTERVAL_MS);
    };
    const stopTimer = () => {
      if (this.timer != null) signals.clearInterval(this.timer);
      this.timer = null;
    };
    let online = true;
    this.stopFns.push(
      signals.onForeground((active) => {
        if (active) {
          startTimer();
          void this.outbox.wake().then(tick, this.onError);
        } else stopTimer();
      }),
      signals.onConnectivity((now) => {
        const back = now && !online;
        online = now;
        if (back) void this.outbox.wake().then(tick, this.onError);
      }),
      stopTimer,
    );
    startTimer();
    void this.outbox.recover().then(tick, this.onError);
  }

  stop(): void {
    for (const fn of this.stopFns.splice(0)) fn();
  }
}

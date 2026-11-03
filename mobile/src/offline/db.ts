// The phone's own SQLite database (prd/08 §7): the outbox of writes waiting for the server, the
// last server copy of each synced entity, and small sync state (the `/sync/changes` cursor).
//
// Every statement goes through one queue. expo-sqlite has a single connection, and an `await`
// inside a transaction would otherwise let another caller's statement run in the middle of it;
// the queue makes each `transaction()` atomic from JavaScript's point of view as well as
// SQLite's. The same code runs on the phone (expo-sqlite) and in the tests (Node's built-in
// SQLite), so the outbox's SQL is tested against a real SQLite engine.
import { openDatabaseAsync } from 'expo-sqlite';

export type SqlValue = string | number | null;

/** The four calls the outbox needs, with no locking. */
export interface RawDb {
  exec(sql: string): Promise<void>;
  run(sql: string, params?: SqlValue[]): Promise<number>; // rows changed
  all<T>(sql: string, params?: SqlValue[]): Promise<T[]>;
}

export interface SqlDb extends RawDb {
  first<T>(sql: string, params?: SqlValue[]): Promise<T | null>;
  /** Run `fn` inside BEGIN IMMEDIATE … COMMIT, with no other statement in between. */
  transaction<T>(fn: (tx: SqlDb) => Promise<T>): Promise<T>;
}

const MIGRATIONS: string[] = [
  // v1 (prd/08 §7). Beyond the spec's columns: `seq` orders operations made in the same
  // millisecond, and `failing_since` times the 10-minute retry window for server errors
  // (prd/02 §7.3) separately from the 30 days network errors get.
  `CREATE TABLE outbox (
     op_id TEXT PRIMARY KEY,
     seq INTEGER NOT NULL UNIQUE,
     entity TEXT NOT NULL,
     entity_id TEXT NOT NULL,
     method TEXT NOT NULL,
     path TEXT NOT NULL,
     body TEXT,
     created_at TEXT NOT NULL,
     attempts INTEGER NOT NULL DEFAULT 0,
     next_attempt_at TEXT NOT NULL,
     state TEXT NOT NULL DEFAULT 'pending',
     last_error TEXT,
     failing_since TEXT
   );
   CREATE INDEX outbox_ready ON outbox(state, next_attempt_at);
   CREATE INDEX outbox_entity ON outbox(entity, entity_id, seq);
   CREATE TABLE entity_cache (
     entity TEXT NOT NULL,
     id TEXT NOT NULL,
     row_version INTEGER NOT NULL,
     local_date TEXT,
     data TEXT NOT NULL,
     PRIMARY KEY (entity, id)
   );
   CREATE INDEX entity_cache_day ON entity_cache(entity, local_date);
   CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);`,
  // v2 (M4 S6). `photo_queue`: meal photos waiting for recognition, and the result until the
  // user confirms it (prd/08 §4.1, offline). `meal_preview`: what a saved meal adds to Today
  // while its PUT is still queued, so the ring moves at once and stays right offline.
  `CREATE TABLE photo_queue (
     photo_id TEXT PRIMARY KEY,
     file_uri TEXT NOT NULL,
     captured_at TEXT NOT NULL,
     width INTEGER NOT NULL,
     height INTEGER NOT NULL,
     state TEXT NOT NULL DEFAULT 'waiting',
     attempts INTEGER NOT NULL DEFAULT 0,
     result TEXT,
     last_error TEXT
   );
   CREATE TABLE meal_preview (id TEXT PRIMARY KEY, local_date TEXT NOT NULL, data TEXT NOT NULL);
   CREATE INDEX meal_preview_day ON meal_preview(local_date);`,
];

/** Bring the schema up to date, one `user_version` at a time. */
export async function migrate(db: SqlDb): Promise<void> {
  const row = await db.first<{ user_version: number }>('PRAGMA user_version');
  const current = row?.user_version ?? 0;
  for (let v = current; v < MIGRATIONS.length; v += 1) {
    await db.transaction(async (tx) => {
      await tx.exec(MIGRATIONS[v]!);
      await tx.exec(`PRAGMA user_version = ${v + 1}`);
    });
  }
}

/** Wrap a raw connection in the statement queue. */
export function serialized(raw: RawDb): SqlDb {
  let tail: Promise<unknown> = Promise.resolve();
  const queue = <T>(task: () => Promise<T>): Promise<T> => {
    const run = tail.then(task);
    tail = run.catch(() => undefined);
    return run;
  };

  // Inside a transaction, statements go straight to the connection: the queue is already held.
  const inner: SqlDb = {
    exec: (sql) => raw.exec(sql),
    run: (sql, params) => raw.run(sql, params),
    all: (sql, params) => raw.all(sql, params),
    first: async (sql, params) => (await raw.all<never>(sql, params))[0] ?? null,
    transaction: (fn) => fn(inner), // already atomic
  };

  return {
    exec: (sql) => queue(() => raw.exec(sql)),
    run: (sql, params) => queue(() => raw.run(sql, params)),
    all: (sql, params) => queue(() => raw.all(sql, params)),
    first: (sql, params) => queue(() => inner.first(sql, params)),
    transaction: (fn) =>
      queue(async () => {
        await raw.exec('BEGIN IMMEDIATE');
        try {
          const result = await fn(inner);
          await raw.exec('COMMIT');
          return result;
        } catch (error) {
          await raw.exec('ROLLBACK');
          throw error;
        }
      }),
  };
}

let opened: Promise<SqlDb> | null = null;

/** The app's database, opened and migrated once. */
export function appDb(): Promise<SqlDb> {
  opened ??= (async () => {
    const native = await openDatabaseAsync('carefity.db');
    await native.execAsync('PRAGMA journal_mode = WAL');
    const db = serialized({
      exec: (sql) => native.execAsync(sql),
      run: async (sql, params = []) => (await native.runAsync(sql, params)).changes,
      all: (sql, params = []) => native.getAllAsync(sql, params),
    });
    await migrate(db);
    return db;
  })();
  return opened;
}

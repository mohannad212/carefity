/**
 * @jest-environment node
 */
// prd/08 §7 against a real SQLite engine and a fake server with the backend's idempotency and
// version rules: 100 queued operations under faults sync with no duplicates or losses;
// collapsing; per-entity order; conflicts (Keep mine / Use theirs); expiry; the clock check.
import { newId, observeServerTime, resetClockOffset } from '@/api/ids';
import type { SqlDb } from '@/offline/db';
import { deleteMeal, localMeals, saveMeal } from '@/offline/meals';
import { type OpError, Outbox, type OutboxOp } from '@/offline/outbox';
import { pullChanges } from '@/offline/sync';

import { type Fault, MealServer, mealClient, memoryDb, seeded } from './mealServer';

const T0 = Date.parse('2026-11-03T12:00:00Z');
const DAY = 86400_000;

function meal(note: string, day = '2026-11-03') {
  return { occurred_at: `${day}T12:31:00-06:00`, timezone: 'America/Chicago', meal_type: 'lunch' as const,
           source: 'search' as const, note, items: [] };
}

interface Setup {
  db: SqlDb;
  server: MealServer;
  outbox: Outbox;
  clock: { now: number };
  conflicts: OpError[];
  failures: OpError[];
}

async function setup(random: () => number = () => 0.5): Promise<Setup> {
  const db = await memoryDb();
  const server = new MealServer();
  const clock = { now: T0 };
  server.serverNow = () => clock.now;
  const conflicts: OpError[] = [];
  const failures: OpError[] = [];
  const outbox = new Outbox({
    db, client: mealClient(server), now: () => clock.now, random,
    events: { conflict: (_op, e) => conflicts.push(e), failed: (_op, e) => failures.push(e) },
  });
  return { db, server, outbox, clock, conflicts, failures };
}

/** Flush, let backoffs pass, and repeat until the queue is empty (or give up). */
async function drain(s: Setup, rounds = 200): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await s.outbox.flush();
    const left = await s.db.first<{ n: number }>("SELECT COUNT(*) AS n FROM outbox WHERE state IN ('pending', 'in_flight')");
    if (!left?.n) return;
    s.clock.now += 61_000;
  }
  throw new Error('the outbox did not drain');
}

const all = (db: SqlDb) => db.all<OutboxOp>('SELECT * FROM outbox ORDER BY seq');

afterEach(resetClockOffset);

describe('100 queued operations under faults', () => {
  // 'interleaved': writes arrive while flushes are under way, so many collapse.
  // 'each': every write is sent before the next, so all 100 reach the faulty server.
  it.each([
    ['interleaved', 1], ['interleaved', 2], ['interleaved', 3], ['interleaved', 4], ['interleaved', 5],
    ['each', 6], ['each', 7], ['each', 8],
  ] as const)('sync with no duplicates and no losses (%s, seed %i)', async (mode, seed) => {
    const random = seeded(seed);
    const s = await setup(random);
    const faults: Fault[] = ['drop-before', 'drop-after', '503'];
    const injected = { 'drop-before': 0, 'drop-after': 0, '503': 0 };
    s.server.fault = () => {
      const f = random() < 0.35 ? faults[Math.floor(random() * 3)]! : 'none';
      if (f !== 'none') injected[f] += 1;
      return f;
    };

    // The model of what the user did: the last note of each meal, or deleted.
    const expected = new Map<string, string | null>();
    const ids = Array.from({ length: 25 }, () => newId(s.clock.now));
    let ops = 0;
    let flushes: Promise<void>[] = [];
    while (ops < 100) {
      const id = ids[Math.floor(random() * ids.length)]!;
      if (expected.get(id) === null) continue; // deleted meals stay deleted
      if (expected.has(id) && random() < 0.15) {
        await deleteMeal(s.outbox, id);
        expected.set(id, null);
      } else {
        const note = `note-${ops}`;
        await saveMeal(s.outbox, id, meal(note));
        expected.set(id, note);
      }
      ops += 1;
      if (mode === 'each') {
        await s.outbox.flush();
        if (random() < 0.5) s.clock.now += 61_000; // sometimes a backoff ends before the next write
      } else {
        // Writes keep coming while earlier flushes are still sending.
        if (random() < 0.3) flushes.push(s.outbox.flush());
        if (random() < 0.1) s.clock.now += 61_000;
      }
    }
    await Promise.all(flushes);
    flushes = [];
    await drain(s);

    for (const [id, note] of expected) {
      if (note === null) expect(s.server.meals.has(id)).toBe(false);
      else expect(s.server.meals.get(id)?.note).toBe(note); // the last edit won: nothing lost
    }
    for (const count of s.server.creates.values()) expect(count).toBe(1); // nothing created twice
    expect(s.server.meals.size).toBe([...expected.values()].filter((n) => n !== null).length);
    expect(s.conflicts).toEqual([]);
    expect(s.failures).toEqual([]);
    expect(await all(s.db)).toEqual([]);
    // Every kind of fault really happened, including lost responses to writes that landed.
    expect(Math.min(...Object.values(injected))).toBeGreaterThan(0);
    if (mode === 'each') expect(s.server.calls.length).toBeGreaterThan(100);
    // The local copy matches the server's for every surviving meal.
    for (const [id, note] of expected) {
      const cached = await s.db.first<{ data: string }>("SELECT data FROM entity_cache WHERE entity = 'meal' AND id = ?", [id]);
      expect(cached ? (JSON.parse(cached.data) as { note: string }).note : null).toBe(note);
    }
  });

  it('negative control: without collapsing-safe keys, a lost response makes a second create', async () => {
    // Sending the same create twice under two keys is exactly what one key per operation
    // prevents: the server sees a second create and answers 409.
    const s = await setup();
    const id = newId(T0);
    const client = mealClient(s.server);
    await client.request('PUT', `/v1/meals/${id}`, { body: { ...meal('a'), row_version: null }, idempotencyKey: newId() });
    await expect(client.request('PUT', `/v1/meals/${id}`, { body: { ...meal('a'), row_version: null }, idempotencyKey: newId() }))
      .rejects.toMatchObject({ code: 'VERSION_CONFLICT' });
  });
});

describe('collapsing', () => {
  it('three saves of an unsent meal are one operation with the first op_id and the last body', async () => {
    const s = await setup();
    const id = newId(T0);
    const first = await saveMeal(s.outbox, id, meal('a'));
    expect(await saveMeal(s.outbox, id, meal('b'))).toBe(first);
    expect(await saveMeal(s.outbox, id, meal('c'))).toBe(first);
    const ops = await all(s.db);
    expect(ops).toHaveLength(1);
    expect(JSON.parse(ops[0]!.body!)).toMatchObject({ note: 'c', row_version: null });
  });

  it('deleting a meal that never reached the server leaves nothing to send', async () => {
    const s = await setup();
    const id = newId(T0);
    await saveMeal(s.outbox, id, meal('a'));
    expect(await deleteMeal(s.outbox, id)).toBeNull();
    expect(await all(s.db)).toEqual([]);
    await s.outbox.flush();
    expect(s.server.calls).toEqual([]);
  });

  it('a save after a send that may have reached the server queues behind it, never under its key', async () => {
    const s = await setup();
    const id = newId(T0);
    s.server.fault = () => 'drop-after'; // the create lands, the answer is lost
    await saveMeal(s.outbox, id, meal('a'));
    await s.outbox.flush();
    s.server.fault = () => 'none';
    await saveMeal(s.outbox, id, meal('b'));
    const ops = await all(s.db);
    expect(ops).toHaveLength(2);
    expect(ops[0]!.attempts).toBe(1);
    await drain(s);
    expect(s.server.meals.get(id)).toMatchObject({ note: 'b', row_version: 2 });
    expect(s.conflicts).toEqual([]); // the replay moved the edit onto version 1
  });

  it('a delete removes the waiting save of a synced meal and is sent', async () => {
    const s = await setup();
    const id = newId(T0);
    await saveMeal(s.outbox, id, meal('a'));
    await s.outbox.flush();
    await saveMeal(s.outbox, id, meal('b'));
    await deleteMeal(s.outbox, id);
    const ops = await all(s.db);
    expect(ops.map((o) => o.method)).toEqual(['DELETE']);
    await s.outbox.flush();
    expect(s.server.meals.has(id)).toBe(false);
    expect(await s.db.first("SELECT 1 FROM entity_cache WHERE id = ?", [id])).toBeNull();
  });
});

describe('order', () => {
  it('runs one entity strictly in order and different entities up to 3 at a time', async () => {
    const s = await setup();
    s.server.delayMs = 5;
    const ids = Array.from({ length: 6 }, () => newId(T0));
    for (const id of ids) await saveMeal(s.outbox, id, meal('v1'));
    await s.outbox.flush();
    expect(s.server.maxInFlight).toBe(3);

    s.server.maxInFlight = 0;
    s.server.calls = [];
    const one = ids[0]!;
    s.server.fault = () => 'drop-after';
    await saveMeal(s.outbox, one, meal('v2'));
    await s.outbox.flush(); // sent, answer lost: attempts = 1
    s.server.fault = () => 'none';
    await saveMeal(s.outbox, one, meal('v3'));
    await deleteMeal(s.outbox, one);
    await drain(s);
    expect(s.server.calls.map((c) => [c.method, (c.body as { note?: string } | undefined)?.note])).toEqual([
      ['PUT', 'v2'], ['PUT', 'v2'], ['DELETE', undefined],
    ]);
    expect(s.server.maxInFlight).toBe(1);
  });
});

describe('conflicts', () => {
  async function conflicted() {
    const s = await setup();
    const id = newId(T0);
    await saveMeal(s.outbox, id, meal('mine-1'));
    await s.outbox.flush(); // v1 here and on the server
    s.server.editElsewhere(id, 'theirs'); // v2 on another device
    await saveMeal(s.outbox, id, meal('mine-2')); // edited from v1
    await s.outbox.flush();
    const [op] = await all(s.db);
    return { s, id, op: op! };
  }

  it('marks the item conflict, holds later edits, and reports the server copy', async () => {
    const { s, id, op } = await conflicted();
    expect(op.state).toBe('conflict');
    expect(s.conflicts[0]?.current).toMatchObject({ id, row_version: 2, note: 'theirs' });
    await saveMeal(s.outbox, id, meal('mine-3'));
    await s.outbox.flush();
    expect(s.server.meals.get(id)?.note).toBe('theirs'); // nothing sent past the conflict
    expect((await localMeals(s.db, s.outbox, '2026-11-03'))[0]?.sync).toBe('pending');
  });

  it('Keep mine re-sends on top of the server version, under a new key', async () => {
    const { s, id, op } = await conflicted();
    await s.outbox.keepMine(op.op_id);
    const [resent] = await all(s.db);
    expect(resent!.op_id).not.toBe(op.op_id); // the old key's 409 would be replayed
    expect(JSON.parse(resent!.body!)).toMatchObject({ row_version: 2, note: 'mine-2' });
    await drain(s);
    expect(s.server.meals.get(id)).toMatchObject({ note: 'mine-2', row_version: 3 });
  });

  it('Keep mine also moves a later queued edit onto the new version', async () => {
    const { s, id, op } = await conflicted();
    await saveMeal(s.outbox, id, meal('mine-3'));
    await s.outbox.keepMine(op.op_id);
    await drain(s);
    expect(s.server.meals.get(id)).toMatchObject({ note: 'mine-3', row_version: 4 });
    expect(s.conflicts).toHaveLength(1);
  });

  it('Use theirs takes the server copy and drops my queued changes', async () => {
    const { s, id, op } = await conflicted();
    await saveMeal(s.outbox, id, meal('mine-3'));
    const theirs = await s.outbox.useTheirs(op.op_id);
    expect(theirs).toMatchObject({ note: 'theirs', row_version: 2 });
    expect(await all(s.db)).toEqual([]);
    const [shown] = await localMeals(s.db, s.outbox, '2026-11-03');
    expect(shown).toMatchObject({ sync: 'synced', local: null, server: { note: 'theirs' } });
    await s.outbox.flush();
    expect(s.server.meals.get(id)).toMatchObject({ note: 'theirs', row_version: 2 });
  });
});

describe('failures and expiry', () => {
  it('retries network errors for days but server errors only for 10 minutes', async () => {
    const s = await setup();
    const a = newId(T0);
    s.server.fault = () => 'drop-before';
    await saveMeal(s.outbox, a, meal('a'));
    for (let i = 0; i < 20; i += 1) { await s.outbox.flush(); s.clock.now += 2 * 60 * 60_000; }
    expect((await all(s.db))[0]).toMatchObject({ state: 'pending', attempts: 20 });

    const b = await setup();
    b.server.fault = () => '503';
    await saveMeal(b.outbox, newId(T0), meal('b'));
    for (let i = 0; i < 12; i += 1) { await b.outbox.flush(); b.clock.now += 61_000; }
    expect((await all(b.db))[0]).toMatchObject({ state: 'failed' });
    expect(b.failures[0]?.code).toBe('SERVICE_UNAVAILABLE');
  });

  it('warns after 25 days, fails after 30, and keeps the entry visible as not synced', async () => {
    const s = await setup();
    s.server.fault = () => 'drop-before';
    const id = newId(T0);
    await saveMeal(s.outbox, id, meal('offline'));
    s.clock.now = T0 + 26 * DAY;
    expect(await s.outbox.health()).toMatchObject({ pending: 1, warnUnsynced: true });
    s.clock.now = T0 + 31 * DAY;
    await s.outbox.flush();
    expect(s.failures.map((f) => f.code)).toEqual(['EXPIRED']);
    expect(await s.outbox.health()).toMatchObject({ pending: 0, failed: 1, warnUnsynced: false });
    expect(await localMeals(s.db, s.outbox, '2026-11-03')).toEqual([
      expect.objectContaining({ id, sync: 'failed', local: expect.objectContaining({ note: 'offline' }) }),
    ]);
  });

  it('a 4xx that is not a conflict fails at once and is never retried', async () => {
    const s = await setup();
    await saveMeal(s.outbox, 'not-a-uuid7-0000-0000-000000000000', meal('x'));
    await s.outbox.flush();
    s.clock.now += 61_000;
    await s.outbox.flush();
    expect(s.server.calls).toHaveLength(1);
    expect(s.failures.map((f) => f.code)).toEqual(['INVALID_CLIENT_ID']);
  });

  it('a send interrupted by the app being killed is sent again after recover()', async () => {
    const s = await setup();
    await saveMeal(s.outbox, newId(T0), meal('a'));
    await s.db.run("UPDATE outbox SET state = 'in_flight'");
    await s.outbox.flush();
    expect(s.server.calls).toHaveLength(0);
    await s.outbox.recover();
    await s.outbox.flush();
    expect(s.server.meals.size).toBe(1);
  });

  it('wake() makes network failures ready now, so a reconnect does not wait out the backoff', async () => {
    const s = await setup(() => 1);
    s.server.fault = () => 'drop-before';
    await saveMeal(s.outbox, newId(T0), meal('a'));
    for (let i = 0; i < 8; i += 1) { s.clock.now += 61_000; await s.outbox.flush(); }
    s.server.fault = () => 'none';
    s.clock.now += 1000; // well inside the 60 s backoff of the last failure
    await s.outbox.flush();
    expect(s.server.meals.size).toBe(0);
    await s.outbox.wake();
    await s.outbox.flush();
    expect(s.server.meals.size).toBe(1);
  });
});

describe('the clock check', () => {
  it('a phone an hour fast makes ids the server refuses, until it adopts server time', async () => {
    const s = await setup();
    const phoneNow = T0 + 60 * 60_000;
    await saveMeal(s.outbox, newId(phoneNow), meal('fast clock'));
    await s.outbox.flush();
    expect(s.failures.map((f) => f.code)).toEqual(['INVALID_CLIENT_ID']);

    observeServerTime(new Date(T0).toISOString(), phoneNow);
    await saveMeal(s.outbox, newId(phoneNow), meal('adjusted'));
    await s.outbox.flush();
    expect([...s.server.meals.values()].map((m) => m.note)).toEqual(['adjusted']);
  });
});

describe('pulling changes', () => {
  it('merges by id keeping the higher row_version, applies deletions, and pages to the end', async () => {
    const s = await setup();
    const [a, b, c] = [newId(T0), newId(T0), newId(T0)];
    const row = (id: string, v: number, note: string) => ({ id, row_version: v, local_date: '2026-11-03', note });
    await s.db.run("INSERT INTO entity_cache VALUES ('meal', ?, 5, '2026-11-03', ?)", [a, JSON.stringify(row(a, 5, 'local-newer'))]);
    await s.db.run("INSERT INTO entity_cache VALUES ('meal', ?, 1, '2026-11-03', ?)", [c, JSON.stringify(row(c, 1, 'c'))]);
    s.server.pages = [
      { meals: [row(a, 4, 'older'), row(b, 1, 'b1')], deleted: [], has_more: true },
      { meals: [row(b, 2, 'b2')], deleted: [{ entity: 'meal', id: c, deleted_at: '2026-11-03T12:00:00Z' }], has_more: false },
    ];
    const result = await pullChanges(s.db, mealClient(s.server));
    expect(result.deleted).toBe(1);
    const notes = await s.db.all<{ id: string; data: string }>("SELECT id, data FROM entity_cache ORDER BY id");
    expect(Object.fromEntries(notes.map((n) => [n.id, (JSON.parse(n.data) as { note: string }).note]))).toEqual({ [a]: 'local-newer', [b]: 'b2' });
    expect(await s.db.first<{ value: string }>("SELECT value FROM kv WHERE key = 'sync.cursor'")).toEqual({ value: expect.stringMatching(/^cursor-/) });
    const gets = s.server.calls.filter((x) => x.method === 'GET');
    expect(gets).toHaveLength(2);
  });
});

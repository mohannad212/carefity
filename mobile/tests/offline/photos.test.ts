/**
 * @jest-environment node
 */
// The offline photo queue (prd/08 §4.1, "Offline") on a real SQLite engine: a photo taken with
// no connection waits, is recognised once the phone is back online, and waits again for the
// user's confirmation; server refusals are kept for the user; a crash mid-request is
// recovered; sign-out leaves no photo behind. Plus the pending-meal previews behind Today.
import { ApiError, NetworkError } from '@/api/errors';
import { addPending, pendingMeals, removePending } from '@/offline/pending';
import { PhotoQueue, type QueuedPhoto, type RecognitionOut } from '@/offline/photos';
import { Outbox } from '@/offline/outbox';
import { saveMeal } from '@/offline/meals';

import { MealServer, mealClient, memoryDb } from './mealServer';

const RESULT = { photo_id: 'p', depth_source: 'monocular', warnings: [], items: [], fallback: { used: false, skipped_reason: null },
                 usage: { feature: 'ai_food_scan', used: 0, limit: 5, bonus: 0 } } as RecognitionOut;

const apiError = (status: number, code: string) =>
  new ApiError({ status, code, message: code, details: {}, requestId: null, retryAfter: null });

async function setup() {
  const db = await memoryDb();
  const deleted: string[] = [];
  const answer: { next: () => Promise<RecognitionOut> } = { next: async () => RESULT };
  const sent: string[] = [];
  const queue = new PhotoQueue({
    db, deleteFile: (uri) => deleted.push(uri),
    recognise: async (photo: QueuedPhoto) => { sent.push(photo.photo_id); return answer.next(); },
  });
  const add = (id: string, at = '2026-11-03T12:00:00+03:00') =>
    queue.add({ photo_id: id, file_uri: `file:///photos/${id}.jpg`, captured_at: at, width: 1600, height: 1200 });
  return { db, queue, deleted, answer, sent, add };
}

it('offline, a photo waits; back online it is recognised and waits for confirmation', async () => {
  const s = await setup();
  s.answer.next = async () => { throw new NetworkError('offline'); };
  await s.add('p1');
  await s.queue.process();
  expect(await s.queue.get('p1')).toMatchObject({ state: 'waiting', attempts: 1, last_error: 'NETWORK', result: null });

  s.answer.next = async () => RESULT;
  await s.queue.process();
  expect(await s.queue.get('p1')).toMatchObject({ state: 'ready', attempts: 2, result: RESULT, last_error: null });
  await s.queue.process(); // a ready photo is never sent again
  expect(s.sent).toEqual(['p1', 'p1']);
});

it('5xx, 429 and an unavailable model wait for the next trigger; a refusal is kept for the user', async () => {
  const s = await setup();
  for (const [error, state] of [
    [apiError(503, 'SERVICE_UNAVAILABLE'), 'waiting'], [apiError(429, 'RATE_LIMITED'), 'waiting'],
    [apiError(503, 'INFERENCE_UNAVAILABLE'), 'waiting'], [apiError(422, 'IMAGE_TOO_SMALL'), 'failed'],
  ] as const) {
    await s.db.run('DELETE FROM photo_queue');
    s.answer.next = async () => { throw error; };
    await s.add('p1');
    await s.queue.process();
    expect(await s.queue.get('p1')).toMatchObject({ state, last_error: error.code });
  }
  s.answer.next = async () => RESULT;
  await s.queue.retry('p1');
  await s.queue.process();
  expect((await s.queue.get('p1'))?.state).toBe('ready');
});

it('triggers that arrive together share one run, so no photo is sent twice at once', async () => {
  const s = await setup();
  let release!: () => void;
  s.answer.next = () => new Promise((resolve) => { release = () => resolve(RESULT); });
  await s.add('p1');
  const runs = [s.queue.process(), s.queue.process(), s.queue.process()];
  await new Promise((r) => setTimeout(r, 0));
  release();
  await Promise.all(runs);
  expect(s.sent).toEqual(['p1']);
});

it('oldest first, and a photo stuck mid-request after a crash is sent again', async () => {
  const s = await setup();
  await s.add('late', '2026-11-03T13:00:00+03:00');
  await s.add('early', '2026-11-03T08:00:00+03:00');
  await s.db.run("UPDATE photo_queue SET state = 'recognising' WHERE photo_id = 'late'");
  await s.queue.recover();
  await s.queue.process();
  expect(s.sent).toEqual(['early', 'late']);
  expect((await s.queue.list()).map((p) => p.photo_id)).toEqual(['early', 'late']);
});

it('discarding (after Save) and sign-out delete the image files', async () => {
  const s = await setup();
  await s.add('p1');
  await s.add('p2');
  await s.queue.discard('p1');
  expect(s.deleted).toEqual(['file:///photos/p1.jpg']);
  await s.queue.clear();
  expect(s.deleted).toEqual(['file:///photos/p1.jpg', 'file:///photos/p2.jpg']);
  expect(await s.queue.list()).toEqual([]);
});

it('a pending meal shows its queued state until the server copy replaces it; sign-out clears it', async () => {
  const db = await memoryDb();
  const server = new MealServer();
  server.fault = () => 'drop-before';
  const outbox = new Outbox({ db, client: mealClient(server) });
  const id = '019a4b2c-0000-7000-8000-000000000001';
  const totals = { kcal: 300, protein_g: 40, carbs_g: 0, fat_g: 12 };
  await addPending(db, { id, local_date: '2026-11-03', meal_type: 'lunch', occurred_at: '2026-11-03T12:31:00+03:00', names: ['Chicken'], totals });
  await saveMeal(outbox, id, { occurred_at: '2026-11-03T12:31:00+03:00', timezone: 'Asia/Riyadh', meal_type: 'lunch', source: 'photo', items: [] });
  await outbox.flush();
  expect(await pendingMeals(db, '2026-11-03')).toEqual([expect.objectContaining({ id, totals, sync: 'pending' })]);
  expect(await pendingMeals(db, '2026-11-04')).toEqual([]);

  await removePending(db, id);
  expect(await pendingMeals(db, '2026-11-03')).toEqual([]);
  await addPending(db, { id, local_date: '2026-11-03', meal_type: 'lunch', occurred_at: '', names: [], totals: null });
  await outbox.clear();
  expect(await pendingMeals(db, '2026-11-03')).toEqual([]);
});

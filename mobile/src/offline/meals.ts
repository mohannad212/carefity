// Meals through the outbox (prd/08 §7: logging works fully offline). A save is local first:
// the meal is queued under its own UUIDv7, and what the user sees is the last server copy with
// their queued changes on top, marked "not synced" until the server has it.
import type { Meal, MealIn } from '@/api/endpoints';

import type { SqlDb } from './db';
import type { OpState, Outbox } from './outbox';

export type SyncState = 'synced' | 'pending' | 'conflict' | 'failed';

export interface LocalMeal {
  id: string;
  /** The server's copy, with its computed nutrition; null until the first save syncs. */
  server: Meal | null;
  /** The queued version the user saved, when it differs from the server's. */
  local: MealIn | null;
  deleted: boolean;
  sync: SyncState;
}

export function saveMeal(outbox: Outbox, id: string, meal: Omit<MealIn, 'row_version'>): Promise<string | null> {
  return outbox.enqueue({ entity: 'meal', entityId: id, method: 'PUT', path: `/v1/meals/${id}`, body: { ...meal } });
}

export function deleteMeal(outbox: Outbox, id: string): Promise<string | null> {
  return outbox.enqueue({ entity: 'meal', entityId: id, method: 'DELETE', path: `/v1/meals/${id}` });
}

const syncState = (state: OpState): SyncState => (state === 'in_flight' ? 'pending' : state);

/**
 * One day's meals as the user should see them. A queued meal's day is the date part of its
 * `occurred_at`, which the app writes in local time with the offset.
 */
export async function localMeals(db: SqlDb, outbox: Outbox, date: string): Promise<LocalMeal[]> {
  const rows = await db.all<{ id: string; data: string }>(
    "SELECT id, data FROM entity_cache WHERE entity = 'meal' AND local_date = ?", [date],
  );
  const byId = new Map<string, LocalMeal>(
    rows.map((r) => [r.id, { id: r.id, server: JSON.parse(r.data) as Meal, local: null, deleted: false, sync: 'synced' }]),
  );
  for (const op of await outbox.ops('meal')) {
    const entry = byId.get(op.entity_id) ?? { id: op.entity_id, server: null, local: null, deleted: false, sync: 'synced' as SyncState };
    if (op.method === 'PUT' && op.body) {
      const local = JSON.parse(op.body) as MealIn;
      if (local.occurred_at.slice(0, 10) !== date && entry.server == null) continue;
      entry.local = local;
      entry.deleted = false;
    } else if (op.method === 'DELETE') {
      entry.deleted = true;
    }
    entry.sync = syncState(op.state);
    byId.set(op.entity_id, entry);
  }
  return [...byId.values()].filter((m) => !(m.deleted && m.sync !== 'failed'));
}

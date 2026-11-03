// What a saved meal adds to Today before the server has it (prd/08 §4.1: "an optimistic
// insert, and the Today ring updates straight away"). The meal itself is queued in the outbox;
// this table keeps its names and numbers so Today can show it, offline and across restarts,
// until the server's copy arrives with the real day summary. An edit or a delete of a meal the
// server already has is a preview too: it replaces (or hides) the server's copy on Today.
import type { SyncState } from './meals';
import type { SqlDb } from './db';

export interface PendingTotals {
  kcal: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

export interface PendingMeal {
  id: string;
  local_date: string;
  meal_type: string;
  occurred_at: string;
  names: string[];
  /** From `/nutrition/preview` when the meal was saved; null if that couldn't be read. */
  totals: PendingTotals | null;
  /** Deleted on this phone; the server still has it until the DELETE is sent. */
  deleted?: boolean;
}

export interface PendingMealView extends PendingMeal {
  sync: SyncState;
}

export async function addPending(db: SqlDb, meal: PendingMeal): Promise<void> {
  await db.run(
    `INSERT INTO meal_preview (id, local_date, data) VALUES (?, ?, ?)
     ON CONFLICT (id) DO UPDATE SET local_date = excluded.local_date, data = excluded.data`,
    [meal.id, meal.local_date, JSON.stringify(meal)],
  );
}

/** The server has the meal: its own copy (and day summary) replaces the preview. */
export async function removePending(db: SqlDb, id: string): Promise<void> {
  await db.run('DELETE FROM meal_preview WHERE id = ?', [id]);
}

/** One day's previews with the state of their queued write. */
export async function pendingMeals(db: SqlDb, date: string): Promise<PendingMealView[]> {
  const rows = await db.all<{ data: string; state: string | null }>(
    `SELECT p.data,
            (SELECT o.state FROM outbox o WHERE o.entity = 'meal' AND o.entity_id = p.id ORDER BY o.seq DESC LIMIT 1) AS state
       FROM meal_preview p WHERE p.local_date = ? ORDER BY p.id`,
    [date],
  );
  return rows.map((r) => {
    const sync: SyncState = r.state === 'conflict' || r.state === 'failed' ? r.state : r.state == null ? 'synced' : 'pending';
    return { ...(JSON.parse(r.data) as PendingMeal), sync };
  });
}

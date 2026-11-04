// Today's numbers and rows: the server's day, with this phone's unsynced changes on top
// (prd/08 §4.1, §7). A new meal adds to the day; an edit replaces the server's copy of that
// meal; a delete hides it. The ring therefore moves the moment the user saves, online or not.
import type { Day, Meal } from '@/api/endpoints';
import type { SyncState } from '@/offline/meals';
import type { PendingMealView, PendingTotals } from '@/offline/pending';

export interface DayRow {
  id: string;
  mealType: string;
  occurredAt: string;
  names: string[];
  kcal: number | null;
  sync: SyncState;
  /** The server has this meal, so it can be opened in the editor. */
  editable: boolean;
}

export interface DayView {
  rows: DayRow[];
  kcal: number;
  protein: number;
  carbs: number;
  fat: number;
  targets: Day['summary']['targets'] | null;
}

const ZERO: PendingTotals = { kcal: 0, protein_g: 0, carbs_g: 0, fat_g: 0 };

export function mergeDay(day: Day | undefined, pending: PendingMealView[]): DayView {
  const s = day?.summary;
  const total = { ...ZERO, ...(s ? { kcal: s.kcal, protein_g: s.protein_g, carbs_g: s.carbs_g, fat_g: s.fat_g } : {}) };
  const add = (t: PendingTotals | null, sign: 1 | -1) => {
    if (!t) return;
    total.kcal += sign * t.kcal;
    total.protein_g += sign * t.protein_g;
    total.carbs_g += sign * t.carbs_g;
    total.fat_g += sign * t.fat_g;
  };
  const local = new Map(pending.map((p) => [p.id, p]));
  const rows: DayRow[] = [];
  for (const m of day?.meals ?? []) {
    const p = local.get(m.id);
    local.delete(m.id);
    if (!p) {
      rows.push(fromServer(m));
      continue;
    }
    if (p.deleted) {
      add(m.totals, -1);
      continue;
    }
    if (p.totals) {
      add(m.totals, -1);
      add(p.totals, 1);
    }
    rows.push({ id: p.id, mealType: p.meal_type, occurredAt: p.occurred_at, names: p.names,
                kcal: p.totals?.kcal ?? m.totals.kcal, sync: p.sync, editable: true });
  }
  for (const p of local.values()) {
    if (p.deleted) continue;
    add(p.totals, 1);
    rows.push({ id: p.id, mealType: p.meal_type, occurredAt: p.occurred_at, names: p.names, kcal: p.totals?.kcal ?? null,
                sync: p.sync, editable: false });
  }
  rows.sort((a, b) => Date.parse(a.occurredAt) - Date.parse(b.occurredAt));
  return { rows, kcal: total.kcal, protein: total.protein_g, carbs: total.carbs_g, fat: total.fat_g, targets: s?.targets ?? null };
}

const fromServer = (m: Meal): DayRow => ({
  id: m.id, mealType: m.meal_type, occurredAt: m.occurred_at, names: m.items.map((i) => i.display_name),
  kcal: m.totals.kcal, sync: 'synced', editable: true,
});

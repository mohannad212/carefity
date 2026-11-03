// Today's numbers with this phone's unsynced changes on top (prd/08 §4.1, §7), and history's
// day grouping and barcode cleaning.
import type { Day, Meal } from '@/api/endpoints';
import { cleanBarcode } from '@/features/log/barcode';
import { mergeDay } from '@/features/today/merge';
import type { PendingMealView } from '@/offline/pending';

jest.mock('@shopify/flash-list', () => ({ FlashList: () => null }));
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { historyRows } = require('@/features/history/HistoryScreen') as typeof import('@/features/history/HistoryScreen');

const totals = (kcal: number) => ({ kcal, protein_g: kcal / 10, carbs_g: kcal / 20, fat_g: kcal / 40, fiber_g: 0 });
const meal = (id: string, kcal: number, at = '2026-11-03T09:00:00Z', localDate = '2026-11-03'): Meal => ({
  id, row_version: 1, local_date: localDate, meal_type: 'lunch', occurred_at: at, source: 'search', note: null, item_count: 1,
  items: [{ id: `${id}-i`, food_id: 'f', display_name: `Food ${id}`, quantity_g: 100, cooking_method: 'none', position: 0,
            kcal, protein_g: 0, carbs_g: 0, fat_g: 0, fiber_g: null, recognition_id: null }],
  totals: totals(kcal),
});
const day = (...meals: Meal[]): Day => {
  const sum = (k: 'kcal' | 'protein_g' | 'carbs_g' | 'fat_g') => meals.reduce((s, m) => s + m.totals[k], 0);
  return { date: '2026-11-03', meals, summary: { date: '2026-11-03', kcal: sum('kcal'), protein_g: sum('protein_g'), carbs_g: sum('carbs_g'),
                                                 fat_g: sum('fat_g'), fiber_g: 0, meal_count: meals.length,
                                                 targets: { kcal: 2000, protein_g: 140, carbs_g: 200, fat_g: 70 } } };
};
const pending = (id: string, kcal: number | null, extra: Partial<PendingMealView> = {}): PendingMealView => ({
  id, local_date: '2026-11-03', meal_type: 'dinner', occurred_at: '2026-11-03T18:00:00Z', names: [`Local ${id}`],
  totals: kcal == null ? null : { kcal, protein_g: kcal / 10, carbs_g: kcal / 20, fat_g: kcal / 40 }, sync: 'pending', ...extra,
});

it('a new meal adds to the day; an edit replaces the server copy; a delete hides it', () => {
  const v = mergeDay(day(meal('a', 400), meal('b', 300), meal('c', 200)), [
    pending('new', 500), pending('b', 100), pending('c', null, { deleted: true }),
  ]);
  expect(v.kcal).toBe(400 + 100 + 500);
  expect(v.protein).toBeCloseTo(40 + 10 + 50);
  expect(v.rows.map((r) => [r.id, r.kcal, r.sync, r.editable])).toEqual([
    ['a', 400, 'synced', true], ['b', 100, 'pending', true], ['new', 500, 'pending', false],
  ]);
});

it('an edit whose numbers could not be read keeps the server numbers', () => {
  const v = mergeDay(day(meal('a', 400)), [pending('a', null)]);
  expect(v.kcal).toBe(400);
  expect(v.rows[0]).toMatchObject({ kcal: 400, sync: 'pending' });
});

it('offline before the day ever loaded: only what this phone saved, and no target', () => {
  const v = mergeDay(undefined, [pending('x', 250)]);
  expect(v).toMatchObject({ kcal: 250, targets: null });
});

it('history groups meals by day with the total of each day', () => {
  const rows = historyRows([meal('a', 100, '2026-11-03T12:00:00Z'), meal('b', 50, '2026-11-03T08:00:00Z'),
                            meal('c', 70, '2026-11-01T08:00:00Z', '2026-11-01')]);
  expect(rows.map((r) => (r.kind === 'day' ? `${r.date}:${r.kcal}` : r.meal.id))).toEqual(['2026-11-03:150', 'a', 'b', '2026-11-01:70', 'c']);
});

it('barcodes: 8, 12, 13 or 14 digits, spaces and dashes ignored', () => {
  expect(['4006381333931', '0 12345 67890 5', '96385074', '00012345678905', '012-345-678-905'].map(cleanBarcode))
    .toEqual(['4006381333931', '012345678905', '96385074', '00012345678905', '012345678905']);
  expect(['123', '12345678901', 'abcdefgh', ''].map(cleanBarcode)).toEqual([null, null, null, null]);
});

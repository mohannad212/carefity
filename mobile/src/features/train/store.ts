// New personal records to celebrate (prd/08 §4.3). They come from the `progress_updates` of a
// finished workout's `PUT`, which may be answered long after the session ended (offline); the
// celebration shows whenever that happens, over whatever screen is open.
import { create } from 'zustand';

import type { ProgressUpdate } from '@/api/endpoints';

interface TrainState {
  records: ProgressUpdate[];
  /** The last profile save said the plan no longer matches it (`plan_update_suggested`). */
  rebuildSuggested: boolean;
  celebrate(updates: ProgressUpdate[]): void;
  dismiss(): void;
  setRebuildSuggested(value: boolean): void;
}

export const useTrain = create<TrainState>((set) => ({
  records: [],
  rebuildSuggested: false,
  celebrate: (updates) =>
    set((s) => ({
      records: [...s.records.filter((r) => !updates.some((u) => u.exercise_id === r.exercise_id)), ...updates],
    })),
  dismiss: () => set({ records: [] }),
  setRebuildSuggested: (value) => set({ rebuildSuggested: value }),
}));

/** A workout write the server confirmed: celebrate records, refresh what it changed. */
export function workoutSaved(response: unknown, finished: boolean): ProgressUpdate[] {
  const saved = response as { progress_updates?: ProgressUpdate[] } | undefined;
  const records = (saved?.progress_updates ?? []).filter((u) => u.new_best_e1rm_kg != null);
  if (finished && records.length > 0) useTrain.getState().celebrate(records);
  return records;
}

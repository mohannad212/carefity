// The drafts being reviewed (in memory: a draft is rebuilt from the stored recognition if the
// app restarts), and whether the Log sheet is open.
import { create } from 'zustand';

import type { Draft, DraftItem } from './draft';

interface LogState {
  drafts: Record<string, Draft>;
  sheetOpen: boolean;
  put(draft: Draft): void;
  update(id: string, patch: Partial<Omit<Draft, 'id' | 'items'>>): void;
  updateItem(id: string, key: string, fn: (item: DraftItem) => DraftItem): void;
  removeItem(id: string, key: string): void;
  drop(id: string): void;
  setSheetOpen(open: boolean): void;
}

export const useLog = create<LogState>((set) => ({
  drafts: {},
  sheetOpen: false,
  put: (draft) => set((s) => ({ drafts: { ...s.drafts, [draft.id]: draft } })),
  update: (id, patch) =>
    set((s) => (s.drafts[id] ? { drafts: { ...s.drafts, [id]: { ...s.drafts[id]!, ...patch } } } : s)),
  updateItem: (id, key, fn) =>
    set((s) => {
      const draft = s.drafts[id];
      if (!draft) return s;
      return { drafts: { ...s.drafts, [id]: { ...draft, items: draft.items.map((i) => (i.key === key ? fn(i) : i)) } } };
    }),
  removeItem: (id, key) =>
    set((s) => {
      const draft = s.drafts[id];
      if (!draft) return s;
      return { drafts: { ...s.drafts, [id]: { ...draft, items: draft.items.filter((i) => i.key !== key) } } };
    }),
  drop: (id) =>
    set((s) => {
      const rest = { ...s.drafts };
      delete rest[id];
      return { drafts: rest };
    }),
  setSheetOpen: (sheetOpen) => set({ sheetOpen }),
}));

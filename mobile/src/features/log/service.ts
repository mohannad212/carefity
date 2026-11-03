// The log actions behind the screens (HANDOFF rule 2: screens never call the API directly).
//
// - **Shutter:** the photo is prepared, kept in the photo queue and sent for recognition at
//   once; offline it simply waits there (prd/08 §4.1).
// - **Save:** local first. The meal goes into the outbox under its own id, and its preview
//   into Today, before anything is sent; the outbox sends it now or when the phone is online.
import type { QueryClient } from '@tanstack/react-query';

import { type Candidate } from '@/components';
import { type Day, type Meal, type MealPage, type SearchItem, fetchers, keys } from '@/api/endpoints';
import { newId } from '@/api/ids';
import { localInstant, timeZone } from '@/format/dates';
import { currentOffline } from '@/offline';
import { deleteMeal, saveMeal } from '@/offline/meals';
import { upsertCopy } from '@/offline/outbox';
import { addPending, removePending } from '@/offline/pending';
import type { PendingTotals } from '@/offline/pending';

import { track } from '@/analytics/posthog';

import { type Draft, mealFromDraft, mealLoggedEvent, pendingFromDraft } from './draft';
import { preparePhoto } from './photoFile';

export interface CapturedImage {
  uri: string;
  width: number;
  height: number;
}

/** The shutter: returns the new photo's id, which is also its review draft's id. */
export async function capturePhoto(image: CapturedImage, now: Date = new Date()): Promise<string> {
  const photoId = newId();
  const prepared = await preparePhoto(image.uri, image.width, image.height, photoId);
  const { photos } = await currentOffline();
  await photos.add({ photo_id: photoId, file_uri: prepared.uri, captured_at: localInstant(now),
                     width: prepared.width, height: prepared.height });
  void photos.process();
  return photoId;
}

export async function retryPhoto(photoId: string): Promise<void> {
  const { photos } = await currentOffline();
  await photos.retry(photoId);
  await photos.process();
}

export async function discardPhoto(photoId: string): Promise<void> {
  const { photos } = await currentOffline();
  await photos.discard(photoId);
}

export async function saveDraft(queryClient: QueryClient, draft: Draft, totals: PendingTotals | null): Promise<void> {
  const { db, outbox, photos } = await currentOffline();
  // The preview first: if the server answers before the next line returns, `applied` removes it.
  await addPending(db, pendingFromDraft(draft, totals));
  await saveMeal(outbox, draft.mealId, mealFromDraft(draft, timeZone()));
  if (draft.photoId) await photos.discard(draft.photoId);
  await queryClient.invalidateQueries({ queryKey: keys.pendingMeals });
  if (!draft.editing) track('meal_logged', mealLoggedEvent(draft));
}

/**
 * A logged meal, from what is already cached (Today, history) or the server. The editor works
 * offline on any meal the phone has seen.
 */
export async function loadMeal(queryClient: QueryClient, id: string): Promise<Meal> {
  for (const [, day] of queryClient.getQueriesData<Day>({ queryKey: ['day'] })) {
    const found = day?.meals.find((m) => m.id === id);
    if (found) return found;
  }
  for (const [, pages] of queryClient.getQueriesData<{ pages: MealPage[] }>({ queryKey: keys.meals })) {
    const found = pages?.pages.flatMap((p) => p.items).find((m) => m.id === id);
    if (found) return found;
  }
  return fetchers.meal(id);
}

/**
 * Before an edit or a delete: keep the server's copy, so the queued write carries the
 * `row_version` it was made from (a change from another device then conflicts instead of
 * being overwritten, prd/08 §7).
 */
async function rememberMeal(meal: Meal): Promise<void> {
  const { db } = await currentOffline();
  await upsertCopy(db, 'meal', meal as unknown as Parameters<typeof upsertCopy>[2], true);
}

export async function saveEdit(queryClient: QueryClient, meal: Meal, draft: Draft, totals: PendingTotals | null): Promise<void> {
  await rememberMeal(meal);
  await saveDraft(queryClient, draft, totals);
}

/** Delete a logged meal: hidden from Today at once, removed on the server when the phone is online. */
export async function deleteLoggedMeal(queryClient: QueryClient, meal: Meal): Promise<void> {
  await rememberMeal(meal);
  const { db, outbox } = await currentOffline();
  await addPending(db, { id: meal.id, local_date: meal.local_date, meal_type: meal.meal_type, occurred_at: meal.occurred_at,
                         names: [], totals: null, deleted: true });
  const op = await deleteMeal(outbox, meal.id);
  if (op == null) await removePending(db, meal.id); // it never reached the server: nothing left
  await queryClient.invalidateQueries({ queryKey: keys.pendingMeals });
}

/**
 * A candidate label the user picked, as a food in our catalogue: the best search match for its
 * name. Null when nothing matches, and the user picks from search instead.
 */
export async function foodForCandidate(candidate: Candidate): Promise<SearchItem | null> {
  const found = await fetchers.foodSearch(candidate.display_name, false);
  return found.items[0] ?? null;
}

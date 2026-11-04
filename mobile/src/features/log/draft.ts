// A meal being logged or edited, before Save (prd/08 §4.1): built from a recognition result, a
// food picked in search or by barcode, or a meal already logged (the meal editor), edited on the
// review screen, then turned into one `PUT /meals`.
// Pure functions, so the rules are tested without a screen.
//
// - **Pre-filled:** each item starts at the server's suggested food, cooking method and
//   portion point. A confident single item needs nothing more: Save is the third tap.
// - **Confirmation:** an item the server marks `needs_confirmation` can't be saved until the
//   user picks its food (one tap on the suggestion or a candidate).
// - **Ids:** the meal and each item get their UUIDv7 once, when the draft is made, so a retried
//   save is the same meal (prd/02 §7).
import type { Meal, MealIn, PreviewIn, Recognition, RecognitionItem } from '@/api/endpoints';
import type { Candidate, CookingMethod } from '@/components';
import { isCookingMethod } from '@/components';
import { localInstant } from '@/format/dates';
import type { PendingMeal, PendingTotals } from '@/offline/pending';

export type MealType = MealIn['meal_type'];
export const MEAL_TYPES: readonly MealType[] = ['breakfast', 'lunch', 'dinner', 'snack'];

export interface DraftItem {
  /** The meal item's id. */
  key: string;
  recognitionId: string | null;
  candidates: Candidate[];
  /** The classifier label the user confirmed (for the model's accuracy, prd/02 §5.5). */
  chosenLabel: string | null;
  foodId: string | null;
  displayName: string;
  quantityG: number;
  /** The likely portion range from the photo; null for a food from search. */
  range: { min: number; max: number } | null;
  cookingMethod: CookingMethod;
  cookingMethods: string[];
  /** False while the user still has to say which food this is. */
  confirmed: boolean;
  /** The data licence to show with the food (Open Food Facts' ODbL), when it has one. */
  attribution?: string | null;
  /** The portion the photo suggested, to tell whether the user moved the slider. */
  suggestedG?: number;
}

export interface Draft {
  /** The draft's key on the phone (the photo's id for a photo). */
  id: string;
  /** The meal's id. */
  mealId: string;
  source: MealIn['source'];
  photoId: string | null;
  mealType: MealType;
  /** Local time with offset: the shutter time for a photo, the moment of logging otherwise. */
  occurredAt: string;
  items: DraftItem[];
  /** Photo only: AI scans left today, when the plan has a limit. */
  aiScansLeft: number | null;
  /** Editing a meal already logged: its day on the server. Null for a new meal. */
  editing: { localDate: string } | null;
  /** Photo only, for analytics: whether the AI fallback answered, and the depth tier. */
  usedFallback?: boolean;
  depthSource?: string;
}

/** The meal a time of day most likely is; the user can change it. */
export function mealTypeAt(date: Date): MealType {
  return mealTypeAtClock(date.getHours(), date.getMinutes());
}

/** The same, from a local instant's own wall-clock time (`2026-11-03T12:31:00+03:00` is lunch). */
export function mealTypeOf(localInstant: string): MealType {
  return mealTypeAtClock(Number(localInstant.slice(11, 13)), Number(localInstant.slice(14, 16)));
}

function mealTypeAtClock(hours: number, mins: number): MealType {
  const minutes = hours * 60 + mins;
  if (minutes >= 4 * 60 && minutes < 10 * 60 + 30) return 'breakfast';
  if (minutes >= 11 * 60 && minutes < 15 * 60) return 'lunch';
  if (minutes >= 17 * 60 && minutes < 22 * 60) return 'dinner';
  return 'snack';
}

const method = (value: string | null | undefined): CookingMethod => (value && isCookingMethod(value) ? value : 'none');

function itemFromRecognition(item: RecognitionItem, newId: () => string): DraftItem {
  const top = [...item.candidates].sort((a, b) => b.confidence - a.confidence)[0];
  const suggested = item.suggested;
  // The suggestion is the model's top label unless the fallback replaced it.
  const fromModel = suggested != null && !(item.llm_suggestion && item.llm_suggestion.food_id === suggested.food_id);
  return {
    key: newId(),
    recognitionId: item.recognition_id,
    candidates: item.candidates,
    chosenLabel: fromModel && top ? top.label : null,
    foodId: suggested?.food_id ?? null,
    displayName: suggested?.display_name ?? item.llm_suggestion?.display_name ?? top?.display_name ?? '',
    quantityG: Math.round(item.portion.point_g),
    suggestedG: Math.round(item.portion.point_g),
    range: { min: item.portion.min_g, max: item.portion.max_g },
    cookingMethod: method(suggested?.cooking_method),
    cookingMethods: item.cooking_methods,
    confirmed: suggested != null && !item.needs_confirmation,
  };
}

export function aiScansLeft(usage: Recognition['usage']): number | null {
  return usage.limit == null ? null : Math.max(0, usage.limit + usage.bonus - usage.used);
}

export function draftFromRecognition(photoId: string, capturedAt: string, result: Recognition, newId: () => string): Draft {
  return {
    id: photoId,
    mealId: newId(),
    source: 'photo',
    photoId,
    mealType: mealTypeOf(capturedAt),
    occurredAt: capturedAt,
    items: result.items.map((item) => itemFromRecognition(item, newId)),
    aiScansLeft: aiScansLeft(result.usage),
    editing: null,
    usedFallback: result.fallback.used,
    depthSource: result.depth_source,
  };
}

export interface PickedFood {
  id: string;
  name: string;
  /** The amount last logged (a recent food) or the product's serving (a barcode). */
  lastQuantityG?: number | null;
  attribution?: string | null;
}

export const DEFAULT_QUANTITY_G = 100;

export function draftFromFood(food: PickedFood, newId: () => string, now: Date = new Date(),
                              source: 'search' | 'barcode' = 'search'): Draft {
  return {
    id: newId(),
    mealId: newId(),
    source,
    photoId: null,
    mealType: mealTypeAt(now),
    occurredAt: localInstant(now),
    items: [{
      key: newId(), recognitionId: null, candidates: [], chosenLabel: null, foodId: food.id, displayName: food.name,
      quantityG: Math.round(food.lastQuantityG ?? DEFAULT_QUANTITY_G), range: null, cookingMethod: 'none',
      cookingMethods: [], confirmed: true, attribution: food.attribution ?? null,
    }],
    aiScansLeft: null,
    editing: null,
  };
}

/**
 * A logged meal, to edit. Its items keep their ids (the server replaces them in place) and
 * their recognition link; the cooking method stays as logged. The time is shown in local time.
 */
export function draftFromMeal(meal: Meal): Draft {
  const source = (['photo', 'barcode', 'search', 'manual', 'quick_add', 'recipe'] as const)
    .find((x) => x === meal.source) ?? 'manual';
  return {
    id: meal.id,
    mealId: meal.id,
    source,
    photoId: null,
    mealType: (MEAL_TYPES as readonly string[]).includes(meal.meal_type) ? (meal.meal_type as MealType) : 'snack',
    occurredAt: localInstant(new Date(meal.occurred_at)),
    items: [...meal.items].sort((a, b) => a.position - b.position).map((i) => ({
      key: i.id, recognitionId: i.recognition_id, candidates: [], chosenLabel: null, foodId: i.food_id,
      displayName: i.display_name, quantityG: Math.round(i.quantity_g), range: null, cookingMethod: method(i.cooking_method),
      cookingMethods: [], confirmed: true,
    })),
    aiScansLeft: null,
    editing: { localDate: meal.local_date },
  };
}

/** A food picked for one item (a candidate resolved to a food, or search's "Something else"). */
export function withFood(item: DraftItem, food: { id: string; name: string }, label: string | null, methods: string[]): DraftItem {
  const offered = methods.filter(isCookingMethod);
  return {
    ...item,
    foodId: food.id,
    displayName: food.name,
    chosenLabel: label,
    cookingMethods: offered.length > 1 ? offered : [],
    cookingMethod: offered.includes(item.cookingMethod) ? item.cookingMethod : (offered[0] ?? 'none'),
    confirmed: true,
  };
}

/** Why Save is not available yet, or null when it is. */
export function blockReason(draft: Draft): 'empty' | 'unconfirmed' | 'noAmount' | null {
  if (draft.items.length === 0) return 'empty';
  if (draft.items.some((i) => !i.confirmed || i.foodId == null)) return 'unconfirmed';
  if (draft.items.some((i) => !(i.quantityG > 0))) return 'noAmount';
  return null;
}

/** The slider's ends: room around the likely range, or 5 g – 1 kg for a food from search. */
export function sliderBounds(item: DraftItem): { min: number; max: number } {
  const step = 5;
  if (!item.range) return { min: step, max: Math.max(1000, Math.ceil((item.quantityG * 2) / step) * step) };
  const min = Math.max(step, Math.floor((item.range.min * 0.5) / step) * step);
  const max = Math.max(min + step * 4, Math.ceil((item.range.max * 1.6) / step) * step);
  return { min, max };
}

export function previewItems(draft: Draft): PreviewIn['items'] {
  return draft.items
    .filter((i) => i.foodId != null && i.quantityG > 0)
    .map((i) => ({ food_id: i.foodId!, quantity_g: i.quantityG, cooking_method: i.cookingMethod }));
}

export function mealFromDraft(draft: Draft, timezone: string): Omit<MealIn, 'row_version'> {
  return {
    occurred_at: draft.occurredAt,
    timezone,
    meal_type: draft.mealType,
    source: draft.source,
    note: null,
    items: draft.items.map((i, position) => ({
      id: i.key,
      food_id: i.foodId!,
      display_name: i.displayName,
      quantity_g: i.quantityG,
      cooking_method: i.cookingMethod,
      position,
      ...(i.recognitionId ? { recognition_id: i.recognitionId } : {}),
      ...(i.chosenLabel ? { chosen_label: i.chosenLabel } : {}),
    })),
  };
}

/** The `meal_logged` event (prd/13 §5): counts and codes only, never food names or amounts. */
export function mealLoggedEvent(draft: Draft): Record<string, string | number | boolean> {
  return {
    source: draft.source,
    item_count: draft.items.length,
    portion_adjusted: draft.items.some((i) => i.suggestedG != null && i.quantityG !== i.suggestedG),
    ...(draft.source === 'photo'
      ? { used_fallback: !!draft.usedFallback, depth_source: draft.depthSource ?? 'monocular' }
      : {}),
  };
}

/** What Today shows for the meal until the server's copy arrives. */
export function pendingFromDraft(draft: Draft, totals: PendingTotals | null): PendingMeal {
  return {
    id: draft.mealId,
    local_date: draft.editing?.localDate ?? draft.occurredAt.slice(0, 10),
    meal_type: draft.mealType,
    occurred_at: draft.occurredAt,
    names: draft.items.map((i) => i.displayName),
    totals,
  };
}

// The review rules (prd/08 §4.1): what is pre-filled from a recognition, when Save is allowed,
// and the exact `PUT /meals` body a draft becomes.
import type { Recognition } from '@/api/endpoints';
import {
  aiScansLeft, blockReason, draftFromFood, draftFromRecognition, mealFromDraft, mealTypeAt, pendingFromDraft, previewItems,
  sliderBounds, withFood,
} from '@/features/log/draft';

let n = 0;
const ids = () => `00000000-0000-7000-8000-${String((n += 1)).padStart(12, '0')}`;
beforeEach(() => { n = 0; });

const CAPTURED = '2026-11-03T12:31:00+03:00';

function recognition(overrides: Partial<Recognition['items'][number]> = {}, usage = { feature: 'ai_food_scan', used: 1, limit: 5, bonus: 0 }): Recognition {
  return {
    photo_id: 'p1', depth_source: 'monocular', warnings: [],
    fallback: { used: false, skipped_reason: null }, usage,
    items: [{
      recognition_id: 'r1', segment_no: 0, bbox: [0.1, 0.1, 0.5, 0.5],
      candidates: [
        { label: 'food101/grilled_chicken', display_name: 'Grilled chicken', confidence: 0.82, source: 'model' },
        { label: 'food101/chicken_wings', display_name: 'Chicken wings', confidence: 0.09, source: 'model' },
      ],
      llm_suggestion: null,
      suggested: { food_id: 'f-chicken', display_name: 'Chicken breast, grilled', cooking_method: 'grilled' },
      needs_confirmation: false,
      portion: { point_g: 182.4, min_g: 150, max_g: 215, method: 'monocular' },
      cooking_methods: ['grilled', 'fried'],
      ...overrides,
    }],
  };
}

it('a confident single item is pre-filled, so Save is the only tap left', () => {
  const draft = draftFromRecognition('p1', CAPTURED, recognition(), ids);
  expect(blockReason(draft)).toBeNull();
  expect(draft.items[0]).toMatchObject({
    foodId: 'f-chicken', displayName: 'Chicken breast, grilled', quantityG: 182, cookingMethod: 'grilled',
    chosenLabel: 'food101/grilled_chicken', recognitionId: 'r1', range: { min: 150, max: 215 }, confirmed: true,
  });
  expect(draft.mealType).toBe('lunch');
  expect(draft.occurredAt).toBe(CAPTURED); // the shutter time, not the save time
  expect(draft.mealId).not.toBe(draft.id); // the meal has its own id, not the photo's
});

it('an item that needs confirmation blocks Save until the user picks its food', () => {
  const draft = draftFromRecognition('p1', CAPTURED, recognition({ needs_confirmation: true }), ids);
  expect(blockReason(draft)).toBe('unconfirmed');
  const confirmed = { ...draft, items: draft.items.map((i) => ({ ...i, confirmed: true })) };
  expect(blockReason(confirmed)).toBeNull();
});

it('no suggestion means no food until one is picked; picking a candidate keeps its label', () => {
  const draft = draftFromRecognition('p1', CAPTURED, recognition({ suggested: null }), ids);
  expect(draft.items[0]!.foodId).toBeNull();
  expect(blockReason(draft)).toBe('unconfirmed');
  const picked = withFood(draft.items[0]!, { id: 'f-wings', name: 'Chicken wings' }, 'food101/chicken_wings', ['fried', 'baked']);
  expect(picked).toMatchObject({ foodId: 'f-wings', chosenLabel: 'food101/chicken_wings', confirmed: true,
                                 cookingMethods: ['fried', 'baked'], cookingMethod: 'fried' });
  // A food with a single method offers no picker (it would change nothing, prd/03 §4).
  expect(withFood(draft.items[0]!, { id: 'x', name: 'X' }, null, ['none']).cookingMethods).toEqual([]);
});

it('a fallback suggestion is not credited to the model label', () => {
  const draft = draftFromRecognition('p1', CAPTURED, recognition({
    llm_suggestion: { display_name: 'Shakshuka', food_id: 'f-shak', source: 'llm', certainty: 'likely', search_terms: [] },
    suggested: { food_id: 'f-shak', display_name: 'Shakshuka', cooking_method: 'none' },
  }), ids);
  expect(draft.items[0]).toMatchObject({ foodId: 'f-shak', chosenLabel: null });
});

it('an empty plate has nothing to save', () => {
  const r = recognition();
  expect(blockReason(draftFromRecognition('p1', CAPTURED, { ...r, items: [] }, ids))).toBe('empty');
});

it('AI scans left counts the bonus and is null on an unlimited plan', () => {
  expect(aiScansLeft({ feature: 'ai_food_scan', used: 3, limit: 5, bonus: 1 })).toBe(3);
  expect(aiScansLeft({ feature: 'ai_food_scan', used: 9, limit: 5, bonus: 0 })).toBe(0);
  expect(aiScansLeft({ feature: 'ai_food_scan', used: 9, limit: null, bonus: 0 })).toBeNull();
});

it('becomes exactly one PUT /meals body, with ids made once', () => {
  const draft = draftFromRecognition('p1', CAPTURED, recognition(), ids);
  const meal = mealFromDraft(draft, 'Asia/Riyadh');
  expect(meal).toEqual({
    occurred_at: CAPTURED, timezone: 'Asia/Riyadh', meal_type: 'lunch', source: 'photo', note: null,
    items: [{ id: draft.items[0]!.key, food_id: 'f-chicken', display_name: 'Chicken breast, grilled', quantity_g: 182,
              cooking_method: 'grilled', position: 0, recognition_id: 'r1', chosen_label: 'food101/grilled_chicken' }],
  });
  expect(mealFromDraft(draft, 'Asia/Riyadh')).toEqual(meal); // the same draft is the same meal
  expect(pendingFromDraft(draft, null)).toMatchObject({ id: draft.mealId, local_date: '2026-11-03', names: ['Chicken breast, grilled'] });
});

it('a food from search starts at its last amount, or 100 g', () => {
  const now = new Date(2026, 10, 3, 8, 15);
  expect(draftFromFood({ id: 'f1', name: 'Oats', lastQuantityG: 60 }, ids, now).items[0]!.quantityG).toBe(60);
  const fresh = draftFromFood({ id: 'f1', name: 'Oats' }, ids, now);
  expect(fresh).toMatchObject({ source: 'search', mealType: 'breakfast', photoId: null });
  expect(fresh.items[0]).toMatchObject({ quantityG: 100, range: null, recognitionId: null, confirmed: true });
  expect(previewItems(fresh)).toEqual([{ food_id: 'f1', quantity_g: 100, cooking_method: 'none' }]);
});

it('the slider leaves room around the likely range', () => {
  const draft = draftFromRecognition('p1', CAPTURED, recognition(), ids);
  expect(sliderBounds(draft.items[0]!)).toEqual({ min: 75, max: 345 });
  expect(sliderBounds({ ...draft.items[0]!, range: null, quantityG: 100 })).toEqual({ min: 5, max: 1000 });
});

it('guesses the meal from the time of day', () => {
  const at = (h: number, m = 0) => mealTypeAt(new Date(2026, 10, 3, h, m));
  expect([at(7), at(10, 29), at(10, 45), at(12), at(16), at(19), at(23), at(2)])
    .toEqual(['breakfast', 'breakfast', 'snack', 'lunch', 'snack', 'dinner', 'snack', 'snack']);
});

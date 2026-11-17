// Typed reads, as TanStack Query hooks (prd/08 §6.2). Types come from `types/api.gen.ts`, which
// is generated from the backend's OpenAPI contract and checked for freshness in CI (F23), so a
// renamed field fails `tsc` here instead of crashing a screen. Writes of meals go through the
// offline outbox (S3), not through these hooks.
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';

import type { components } from '@/types/api.gen';

import { type ApiClient, api } from './client';
import { ApiError } from './errors';
import { observeServerTime } from './ids';

export type Schemas = components['schemas'];
export type Me = Schemas['MeOut'];
export type MetaConfig = Schemas['MetaConfig'];
export type Day = Schemas['DayOut'];
export type DaySummary = Schemas['DaySummary'];
export type Meal = Schemas['MealOut'];
export type MealIn = Schemas['MealIn'];
export type MealPage = Schemas['MealPage'];
export type SearchResult = Schemas['SearchOut'];
export type RecentFoods = Schemas['RecentOut'];
export type FoodLabels = Schemas['FoodLabelsOut'];
export type SyncChanges = Schemas['Changes'];
export type SearchItem = Schemas['SearchItem'];
export type RecentItem = Schemas['RecentItem'];
export type PreviewIn = Schemas['PreviewIn'];
export type PreviewOut = Schemas['PreviewOut'];
export type Recognition = Schemas['RecognitionOut'];
export type Food = Schemas['FoodOut'];
export type ConsentState = Schemas['ConsentStateOut'];
export type Consents = Record<string, ConsentState>;
export type PatchMe = Schemas['PatchMeIn'];
export type Deletion = Schemas['DeletionOut'];
export type Reauth = Schemas['ReauthOut'];
export type RecognitionItem = Schemas['RecognitionItem'];
export type Profile = Schemas['ProfileOut'];
export type ProfileIn = Schemas['ProfileIn'];
export type SavedProfile = Schemas['SavedProfileOut'];
export type Plan = Schemas['PlanOut'];
export type PlanSession = Schemas['PlanSessionOut'];
export type PlanExercise = Schemas['PlanExerciseOut'];
export type GenerateOut = Schemas['GenerateOut'];
export type Job = Schemas['JobOut'];
export type Workout = Schemas['WorkoutOut'];
export type WorkoutIn = Schemas['WorkoutIn'];
export type WorkoutSetIn = Schemas['SetIn'];
export type SavedWorkout = Schemas['SavedWorkoutOut'];
export type ProgressUpdate = Schemas['ProgressUpdate'];
export type ExerciseProgress = Schemas['ProgressOut'];
export type LibraryExercise = Schemas['ExerciseOut'];
export type HistorySet = Schemas['HistorySet'];
export type WeightIn = Schemas['WeightIn'];

export const keys = {
  me: ['me'] as const,
  config: ['config'] as const,
  day: (date: string) => ['day', date] as const,
  meals: ['meals'] as const,
  meal: (id: string) => ['meal', id] as const,
  consents: ['consents'] as const,
  foodSearch: (q: string, branded: boolean) => ['foods', 'search', q, branded] as const,
  recentFoods: ['foods', 'recent'] as const,
  foodLabels: ['food-labels'] as const,
  preview: (items: PreviewIn['items']) => ['nutrition-preview', items] as const,
  /** Local only: meals saved on this phone that the server hasn't confirmed yet. */
  pendingMeals: ['pending-meals'] as const,
  /** Local only: meal photos waiting for recognition or confirmation. */
  photos: ['photos'] as const,
  profile: ['profile'] as const,
  activePlan: ['plan', 'active'] as const,
  exerciseProgress: ['exercise-progress'] as const,
  exercises: ['exercises'] as const,
  injuries: ['injuries'] as const,
  exerciseHistory: (id: string) => ['exercise-history', id] as const,
  /** Local only: the workout in progress on this phone. */
  activeWorkout: ['workout', 'active'] as const,
};

const SECOND = 1000;
const MINUTE = 60 * SECOND;

/** The plain fetchers, shared by the hooks and by code outside React (the outbox, start-up). */
export const fetchers = {
  async me(client: ApiClient = api): Promise<Me> {
    const me = await client.get<Me>('/v1/me');
    observeServerTime(me.server_time); // the clock check for new ids (prd/08 §7)
    return me;
  },
  config: (client: ApiClient = api) => client.get<MetaConfig>('/v1/meta/config'),
  day: (date: string, client: ApiClient = api) => client.get<Day>(`/v1/days/${date}`),
  meals: (cursor: string | null, client: ApiClient = api) =>
    client.get<MealPage>('/v1/meals', { query: { cursor, limit: 20 } }),
  foodSearch: (q: string, branded: boolean, client: ApiClient = api) =>
    client.get<SearchResult>('/v1/foods/search', { query: { q, branded: branded || undefined } }),
  recentFoods: (client: ApiClient = api) => client.get<RecentFoods>('/v1/foods/recent'),
  foodLabels: (client: ApiClient = api) => client.get<FoodLabels>('/v1/meta/food-labels'),
  meal: (id: string, client: ApiClient = api) => client.get<Meal>(`/v1/meals/${id}`),
  /** A product by its barcode; `404 FOOD_NOT_FOUND` when we don't have it (prd/02 §5.6). */
  barcode: (gtin: string, client: ApiClient = api) => client.get<Food>(`/v1/foods/barcode/${encodeURIComponent(gtin)}`),
  consents: (client: ApiClient = api) => client.get<Consents>('/v1/me/consents'),
  /** The training profile; null until the user has filled it in (`404 NOT_FOUND`). */
  profile: (client: ApiClient = api) => orNull(client.get<Profile>('/v1/me/profile')),
  /** The active plan; null when there is none yet. */
  activePlan: (client: ApiClient = api) => orNull(client.get<Plan>('/v1/plans/active')),
  exerciseProgress: async (client: ApiClient = api) =>
    (await client.get<Schemas['ProgressList']>('/v1/exercise-progress')).progress,
  /** The exercise library (the picker for replacing or adding an exercise). */
  exercises: async (client: ApiClient = api) => (await client.get<Schemas['ExercisesOut']>('/v1/exercises')).exercises,
  /** The user's injuries (resolved ones too; `injuryFit` keeps the current ones). */
  injuries: async (client: ApiClient = api) => (await client.get<Schemas['InjuriesOut']>('/v1/me/injuries')).injuries,
  /** An exercise's recent sets, newest first: the PREVIOUS column of a session. */
  exerciseHistory: async (exerciseId: string, client: ApiClient = api) =>
    (await client.get<Schemas['HistoryOut']>(`/v1/exercises/${exerciseId}/history?limit=30`)).sets,
  /** A read sent as POST (prd/02 §5.6); safe to retry. */
  preview: (items: PreviewIn['items'], client: ApiClient = api) =>
    client.request<PreviewOut>('POST', '/v1/nutrition/preview', { body: { items }, maxAttempts: 3 }),
};

/** A read whose `404 NOT_FOUND` means "not there yet", not an error. */
async function orNull<T>(read: Promise<T>): Promise<T | null> {
  try {
    return await read;
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/** The bootstrap call: at launch, on every return to the foreground, and after purchases. */
export function useMe(enabled = true) {
  return useQuery({ queryKey: keys.me, queryFn: () => fetchers.me(), staleTime: MINUTE,
                    refetchOnWindowFocus: 'always', enabled });
}

export function useConsents() {
  return useQuery({ queryKey: keys.consents, queryFn: () => fetchers.consents(), staleTime: MINUTE });
}

/** Feature switches and the minimum version; re-read on every return to the foreground. */
export function useConfig() {
  return useQuery({ queryKey: keys.config, queryFn: () => fetchers.config(), staleTime: 5 * MINUTE,
                    refetchOnWindowFocus: 'always' });
}

/** One day's summary and meals; `PUT /meals` responses write into it without a refetch. */
export function useDay(date: string) {
  return useQuery({ queryKey: keys.day(date), queryFn: () => fetchers.day(date), staleTime: 30 * SECOND });
}

/** The history list, newest first, by cursor. */
export function useMeals() {
  return useInfiniteQuery({
    queryKey: keys.meals,
    queryFn: ({ pageParam }) => fetchers.meals(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    staleTime: MINUTE,
  });
}

export function useFoodSearch(q: string, branded = false) {
  const query = q.trim();
  return useQuery({ queryKey: keys.foodSearch(query, branded), queryFn: () => fetchers.foodSearch(query, branded),
                    enabled: query.length >= 2, staleTime: 5 * MINUTE });
}

export function useRecentFoods() {
  return useQuery({ queryKey: keys.recentFoods, queryFn: () => fetchers.recentFoods(), staleTime: MINUTE });
}

/** Live numbers under the portion slider; the caller debounces (≤ 1 call per 250 ms). */
export function useNutritionPreview(items: PreviewIn['items']) {
  return useQuery({ queryKey: keys.preview(items), queryFn: () => fetchers.preview(items), enabled: items.length > 0,
                    staleTime: 5 * MINUTE, placeholderData: (previous) => previous });
}

/** The label vocabulary for the manual correction picker; it changes with model releases. */
export function useFoodLabels() {
  return useQuery({ queryKey: keys.foodLabels, queryFn: () => fetchers.foodLabels(), staleTime: 24 * 60 * MINUTE });
}

export function useProfile() {
  return useQuery({ queryKey: keys.profile, queryFn: () => fetchers.profile(), staleTime: 5 * MINUTE });
}

/** The active plan; kept for offline use, so a session can start on a plane. */
export function useActivePlan() {
  return useQuery({ queryKey: keys.activePlan, queryFn: () => fetchers.activePlan(), staleTime: 5 * MINUTE });
}

/** Last top set and best e1RM per exercise: the "last time" line and the suggested loads. */
export function useExerciseProgress() {
  return useQuery({ queryKey: keys.exerciseProgress, queryFn: () => fetchers.exerciseProgress(), staleTime: MINUTE });
}

/** The exercise library; it changes with content releases, so it is kept for a day. */
export function useExerciseLibrary() {
  return useQuery({ queryKey: keys.exercises, queryFn: () => fetchers.exercises(), staleTime: 24 * 60 * MINUTE });
}

/** The user's injuries, for the exercise picker. Cached, so the picker works offline once read. */
export function useInjuries() {
  return useQuery({ queryKey: keys.injuries, queryFn: () => fetchers.injuries(), staleTime: 5 * MINUTE });
}

/** An exercise's recent sets (newest first), for the PREVIOUS column. Cached, so it works offline once read. */
export function useExerciseHistory(exerciseId: string) {
  return useQuery({ queryKey: keys.exerciseHistory(exerciseId), queryFn: () => fetchers.exerciseHistory(exerciseId),
                    staleTime: 5 * MINUTE });
}

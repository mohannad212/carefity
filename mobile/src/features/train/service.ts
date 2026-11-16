// The training actions behind the screens (HANDOFF rule 2: screens never call the API directly).
//
// - **Profile (M5 S7, standing in for the M6 onboarding chat):** height and sex go to
//   `PATCH /me`, a weight to `PUT /weights/{id}`, the rest to `PUT /me/profile` with the
//   `row_version` it was edited from. These need the network: the plan is built from them on
//   the server straight after.
// - **Plan:** `POST /plans/generate` saves a draft, `POST /plans/{id}/activate` makes it the
//   plan and writes the day's targets, so Today's ring is refetched.
// - **Session:** local first, like a meal. The workout in progress is kept on the phone and
//   every change queues the whole workout in the outbox (`offline/workouts.ts`). The finish
//   sends `ended_at`; the server's `progress_updates` arrive through the outbox's `applied`
//   event, whenever the phone is online, and are celebrated then.
import type { QueryClient } from '@tanstack/react-query';

import { track } from '@/analytics/posthog';
import { type ApiClient, api } from '@/api/client';
import { ApiError } from '@/api/errors';
import {
  type GenerateOut, type Job, type LibraryExercise, type Plan, type PlanSession, type Profile, type ProfileIn,
  type SavedProfile, type Schemas, type WeightIn, type WorkoutSetIn, fetchers, keys,
} from '@/api/endpoints';
import { newId } from '@/api/ids';
import { localInstant, timeZone } from '@/format/dates';
import i18n from '@/i18n';
import { currentOffline } from '@/offline';
import {
  type ActiveWorkout, type SessionExercise, deleteWorkout, loadActive, queueWorkout, renumber, storeActive,
} from '@/offline/workouts';
import { updateMe } from '@/features/settings/service';

import { type Alarm, RestTimer, nativeAlarm } from './restTimer';

export type Sex = 'female' | 'male';

export interface ProfileForm {
  profile: Omit<ProfileIn, 'row_version'>;
  height_cm: number | null;
  sex: Sex | null;
  /** A new weigh-in, when the user typed one. */
  weight_kg: number | null;
}

/** Save the form; returns whether the server suggests rebuilding an existing plan. */
export async function saveProfile(queryClient: QueryClient, form: ProfileForm, client: ApiClient = api): Promise<SavedProfile> {
  const me = queryClient.getQueryData<{ user: { height_cm?: number | null; sex?: Sex | null } }>(keys.me);
  const change: { height_cm?: number; sex?: Sex | null } = {};
  if (form.height_cm != null && form.height_cm !== me?.user.height_cm) change.height_cm = form.height_cm;
  if (form.sex !== (me?.user.sex ?? null)) change.sex = form.sex;
  if (Object.keys(change).length > 0) await updateMe(queryClient, change, client);
  if (form.weight_kg != null) {
    const id = newId();
    const weight: WeightIn = { measured_at: localInstant(), timezone: timeZone(), weight_kg: form.weight_kg, source: 'manual' };
    await client.request('PUT', `/v1/weights/${id}`, { body: weight, maxAttempts: 3 });
    track('weight_logged', { source: 'manual' });
  }
  const send = (rowVersion: number | null) =>
    client.request<SavedProfile>('PUT', '/v1/me/profile', { body: { ...form.profile, row_version: rowVersion }, maxAttempts: 2 });
  const cached = queryClient.getQueryData<Profile | null>(keys.profile) ?? null;
  let saved: SavedProfile;
  try {
    saved = await send(cached?.row_version ?? null);
  } catch (error) {
    if (!(error instanceof ApiError && error.code === 'VERSION_CONFLICT')) throw error;
    const fresh = await fetchers.profile(client); // another device saved it meanwhile: mine wins, on top of theirs
    saved = await send(fresh?.row_version ?? null);
  }
  queryClient.setQueryData(keys.profile, saved.profile);
  return saved;
}

/** Build the starter plan and make it the active one. */
/** Pro's personalised plan takes 20–90 s (prd/06 §6); give up waiting after this. */
export const PLAN_WAIT_MS = 150_000;

/** A personalised plan that didn't arrive in time, or whose job failed. */
export class PlanNotReady extends Error {}

export const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** Follow the generate job until the draft exists (`GET /v1/jobs/{id}`, prd/02 §5.14). */
export async function waitForJob(client: ApiClient, jobId: string, sleep: (ms: number) => Promise<void>,
                          now: () => number): Promise<void> {
  const until = now() + PLAN_WAIT_MS;
  for (;;) {
    const job = await client.get<Job>(`/v1/jobs/${jobId}`);
    if (job.status === 'succeeded') return;
    if (job.status === 'failed') throw new PlanNotReady('The plan job failed');
    if (now() >= until) throw new PlanNotReady('The plan took too long');
    await sleep(Math.max(500, job.poll_after_ms));
  }
}

export async function buildPlan(queryClient: QueryClient, reason: 'onboarding' | 'user_request' | 'goal_changed',
                                client: ApiClient = api,
                                sleep: (ms: number) => Promise<void> = wait, now: () => number = Date.now): Promise<Plan> {
  const { job_id, plan_id } = await client.request<GenerateOut>('POST', '/v1/plans/generate', { body: { reason }, maxAttempts: 1 });
  await waitForJob(client, job_id, sleep, now); // a starter plan's job is already done
  const plan = await client.request<Plan>('POST', `/v1/plans/${plan_id}/activate`, { maxAttempts: 2 });
  queryClient.setQueryData(keys.activePlan, plan);
  track('plan_generated', { kind: plan.kind });
  await queryClient.invalidateQueries({ queryKey: ['day'] }); // the new targets
  return plan;
}

/** The plan session for a day: the one scheduled on it, if any. */
export function sessionOn(plan: Plan | null | undefined, date: string): PlanSession | null {
  return plan?.sessions.find((s) => s.scheduled_on === date) ?? null;
}

/** The next session to do: today's, else the first one scheduled after today, else the first. */
export function nextSession(plan: Plan | null | undefined, date: string, done: ReadonlySet<string> = new Set()): PlanSession | null {
  if (!plan) return null;
  const open = plan.sessions.filter((s) => !done.has(s.id));
  return open.find((s) => s.scheduled_on === date)
    ?? open.find((s) => s.scheduled_on != null && s.scheduled_on > date)
    ?? open[0] ?? null;
}

// ---- the session ----

let alarm: Alarm = nativeAlarm;
let timer: RestTimer | null = null;
let clock: () => number = Date.now;

/** Tests swap the phone's alarm and clock. */
export function setAlarm(next: Alarm, now: () => number = Date.now): void {
  alarm = next;
  clock = now;
  timer = null;
}

function restText() {
  return { title: i18n.t('train.rest.doneTitle'), body: i18n.t('train.rest.doneBody') };
}

/** The rest timer of the session in progress, restored from the phone after a restart. */
export function restTimer(workout: ActiveWorkout | null): RestTimer {
  timer ??= new RestTimer(alarm, restText(), clock, workout?.rest ?? null);
  return timer;
}

async function changed(queryClient: QueryClient): Promise<void> {
  await queryClient.invalidateQueries({ queryKey: keys.activeWorkout });
}

export async function activeWorkout(): Promise<ActiveWorkout | null> {
  return loadActive((await currentOffline()).db);
}

/** A plan session's exercises as the session's starting list. */
export function sessionExercises(session: PlanSession | null | undefined): SessionExercise[] {
  return [...(session?.exercises ?? [])].sort((a, b) => a.position - b.position).map((e) => ({
    key: e.id, exercise_id: e.exercise_id, name: e.name, sets: e.sets, rep_min: e.rep_min, rep_max: e.rep_max,
    rest_seconds: e.rest_seconds, load_kg_suggested: e.load_kg_suggested, target_rir: e.target_rir, notes: e.notes,
    plan_exercise_id: e.id,
  }));
}

/** The session's exercises: the ones edited today, else the plan session's. */
export function workoutExercises(workout: ActiveWorkout | null, plan: Plan | null | undefined): SessionExercise[] {
  if (workout?.exercises) return workout.exercises;
  return sessionExercises(plan?.sessions.find((s) => s.id === workout?.plan_session_id));
}

/**
 * The PREVIOUS column: the sets of the last session that had this exercise, in the order they
 * were done (history comes newest first). Row n of today's table shows set n of that session.
 */
export function previousSets(history: readonly { completed_at: string; load_kg: number | null; reps: number }[] | undefined,
                             today: string) {
  const past = (history ?? []).filter((s) => s.completed_at.slice(0, 10) < today);
  const day = past[0]?.completed_at.slice(0, 10);
  return day ? past.filter((s) => s.completed_at.slice(0, 10) === day).reverse() : [];
}

/** Rest after a set of an exercise added or swapped in today. */
export const DEFAULT_REST_SECONDS = 90;
/** The rest timer choices on an exercise. */
export const REST_CHOICES = [null, 30, 60, 90, 120, 180, 240] as const;

/** Start a session (planned or free). A session already in progress is returned instead. */
export async function startWorkout(queryClient: QueryClient, session: PlanSession | null): Promise<ActiveWorkout> {
  const { db } = await currentOffline();
  const existing = await loadActive(db);
  if (existing) return existing;
  const workout: ActiveWorkout = {
    id: newId(clock()), plan_session_id: session?.id ?? null, started_at: localInstant(new Date(clock())),
    timezone: timeZone(), sets: [], exercises: sessionExercises(session), rest: null, queued: false,
  };
  await storeActive(db, workout);
  timer = null;
  track('workout_started', { planned: session != null });
  await changed(queryClient);
  return workout;
}

async function update(queryClient: QueryClient, edit: (w: ActiveWorkout) => ActiveWorkout): Promise<ActiveWorkout | null> {
  const { db, outbox } = await currentOffline();
  const current = await loadActive(db);
  if (!current) return null;
  const next = edit(current);
  const sets = renumber(next.sets);
  const saved: ActiveWorkout = { ...next, sets, queued: true };
  await storeActive(db, saved);
  await queueWorkout(outbox, saved);
  await changed(queryClient);
  return saved;
}

/** Change today's exercise list only: nothing for the server until a set changes. */
async function editExercises(queryClient: QueryClient, plan: Plan | null | undefined,
                             edit: (list: SessionExercise[], w: ActiveWorkout) => { list: SessionExercise[]; sets?: WorkoutSetIn[] }) {
  const { db, outbox } = await currentOffline();
  const current = await loadActive(db);
  if (!current) return;
  const { list, sets } = edit(workoutExercises(current, plan), current);
  const next: ActiveWorkout = { ...current, exercises: list };
  if (sets && sets.length !== current.sets.length) {
    // Sets of a removed or replaced exercise go too, and the server hears about it.
    const saved = { ...next, sets: renumber(sets), queued: current.queued || sets.length > 0 };
    await storeActive(db, saved);
    if (current.queued) await queueWorkout(outbox, saved);
  } else {
    await storeActive(db, next);
  }
  await changed(queryClient);
}

const fromLibrary = (e: LibraryExercise, like?: SessionExercise): SessionExercise => ({
  key: newId(clock()), exercise_id: e.id, name: e.name, sets: like?.sets ?? 3, rep_min: like?.rep_min ?? 8,
  rep_max: like?.rep_max ?? 12, rest_seconds: like ? like.rest_seconds : DEFAULT_REST_SECONDS, load_kg_suggested: null,
  target_rir: like?.target_rir ?? 2, notes: [], plan_exercise_id: like?.plan_exercise_id ?? null,
});

/** Put another exercise in this one's place for today, keeping its sets, reps and rest. */
export function replaceExercise(queryClient: QueryClient, plan: Plan | null | undefined, key: string, by: LibraryExercise) {
  return editExercises(queryClient, plan, (list, w) => {
    const old = list.find((e) => e.key === key);
    if (!old) return { list };
    const stillUsed = list.some((e) => e.key !== key && e.exercise_id === old.exercise_id);
    return { list: list.map((e) => (e.key === key ? fromLibrary(by, old) : e)),
             sets: stillUsed ? w.sets : w.sets.filter((s) => s.exercise_id !== old.exercise_id) };
  });
}

export function addExercise(queryClient: QueryClient, plan: Plan | null | undefined, exercise: LibraryExercise) {
  return editExercises(queryClient, plan, (list) => ({ list: [...list, fromLibrary(exercise)] }));
}

/** Take an exercise out of today's session, with any sets logged for it. */
export function removeExercise(queryClient: QueryClient, plan: Plan | null | undefined, key: string) {
  return editExercises(queryClient, plan, (list, w) => {
    const old = list.find((e) => e.key === key);
    const stillUsed = list.some((e) => e.key !== key && e.exercise_id === old?.exercise_id);
    return { list: list.filter((e) => e.key !== key),
             sets: old && !stillUsed ? w.sets.filter((s) => s.exercise_id !== old.exercise_id) : w.sets };
  });
}

/** One more row in an exercise's set table. */
export function addSetRow(queryClient: QueryClient, plan: Plan | null | undefined, key: string) {
  return editExercises(queryClient, plan, (list) => ({
    list: list.map((e) => (e.key === key ? { ...e, sets: Math.min(e.sets + 1, 20) } : e)) }));
}

/** One row fewer (never below the sets already done, nor below one). */
export function removeSetRow(queryClient: QueryClient, plan: Plan | null | undefined, key: string, done: number) {
  return editExercises(queryClient, plan, (list) => ({
    list: list.map((e) => (e.key === key ? { ...e, sets: Math.max(e.sets - 1, done, 1) } : e)) }));
}

export function setExerciseRest(queryClient: QueryClient, plan: Plan | null | undefined, key: string, seconds: number | null) {
  return editExercises(queryClient, plan, (list) => ({
    list: list.map((e) => (e.key === key ? { ...e, rest_seconds: seconds } : e)) }));
}

/**
 * Pair an exercise with another in a superset (joining the other's, if it has one). The
 * members move next to each other, in the order they were in.
 */
export function supersetWith(queryClient: QueryClient, plan: Plan | null | undefined, key: string, otherKey: string) {
  return editExercises(queryClient, plan, (list) => {
    const me = list.find((e) => e.key === key);
    const other = list.find((e) => e.key === otherKey);
    if (!me || !other) return { list };
    const group = other.superset ?? me.superset ?? Math.max(0, ...list.map((e) => e.superset ?? 0)) + 1;
    const tagged = list.map((e) => (e.key === key || e.key === otherKey || (e.superset != null && e.superset === group)
      ? { ...e, superset: group } : e));
    const members = tagged.filter((e) => e.superset === group);
    const at = tagged.findIndex((e) => e.superset === group);
    const rest = tagged.filter((e) => e.superset !== group);
    return { list: [...rest.slice(0, at), ...members, ...rest.slice(at)] };
  });
}

/** Take an exercise out of its superset (a superset of one is no superset). */
export function leaveSuperset(queryClient: QueryClient, plan: Plan | null | undefined, key: string) {
  return editExercises(queryClient, plan, (list) => {
    const group = list.find((e) => e.key === key)?.superset;
    if (group == null) return { list };
    const left = list.filter((e) => e.superset === group && e.key !== key);
    return { list: list.map((e) => (e.key === key || (left.length < 2 && e.superset === group) ? { ...e, superset: null } : e)) };
  });
}

/** Whether a set of this exercise ends a superset round, so the rest starts after it. */
export function endsRound(list: readonly SessionExercise[], key: string): boolean {
  const me = list.find((e) => e.key === key);
  if (me?.superset == null) return true;
  return list.filter((e) => e.superset === me.superset).at(-1)?.key === key;
}

/** Pro: swap an exercise in the plan for every session from today (`POST /plans/active/swap-exercise`). */
export async function replaceInPlan(queryClient: QueryClient, planExerciseId: string, exerciseId: string,
                                    client: ApiClient = api): Promise<void> {
  await client.request<Schemas['SwapOut']>('POST', '/v1/plans/active/swap-exercise', {
    body: { plan_exercise_id: planExerciseId, reason: 'preference', replacement_exercise_id: exerciseId },
  });
  await queryClient.invalidateQueries({ queryKey: keys.activePlan });
}

export type SetType = NonNullable<WorkoutSetIn['set_type']>;

export interface SetEntry {
  exercise_id: string;
  reps: number;
  load_kg: number | null;
  rir: number | null;
  set_type?: SetType;
}

/** Log a set and start the rest that follows it (`restSeconds` from the plan). */
export async function logSet(queryClient: QueryClient, entry: SetEntry, restSeconds: number | null): Promise<ActiveWorkout | null> {
  const set: WorkoutSetIn = { id: newId(clock()), exercise_id: entry.exercise_id, set_no: 1, reps: entry.reps,
                              load_kg: entry.load_kg, rir: entry.rir, is_warmup: entry.set_type === 'warmup',
                              set_type: entry.set_type ?? 'normal',
                              completed_at: localInstant(new Date(clock())) };
  const logged = await update(queryClient, (w) => ({ ...w, sets: [...w.sets, set] }));
  if (logged && restSeconds && restSeconds > 0) await startRest(queryClient, restSeconds);
  return logged;
}

export function editSet(queryClient: QueryClient, setId: string,
                        change: Partial<Pick<WorkoutSetIn, 'reps' | 'load_kg' | 'rir' | 'set_type'>>) {
  const full = change.set_type ? { ...change, is_warmup: change.set_type === 'warmup' } : change;
  return update(queryClient, (w) => ({ ...w, sets: w.sets.map((s) => (s.id === setId ? { ...s, ...full } : s)) }));
}

export function removeSet(queryClient: QueryClient, setId: string) {
  return update(queryClient, (w) => ({ ...w, sets: w.sets.filter((s) => s.id !== setId) }));
}

async function saveRest(queryClient: QueryClient): Promise<void> {
  const { db } = await currentOffline();
  const current = await loadActive(db);
  if (!current) return;
  await storeActive(db, { ...current, rest: timer?.current ?? null });
  await changed(queryClient);
}

export async function startRest(queryClient: QueryClient, seconds: number): Promise<void> {
  const { db } = await currentOffline();
  await restTimer(await loadActive(db)).start(seconds);
  await saveRest(queryClient);
}

/** "+15 s" or "−15 s" (`seconds` < 0); taking it past the end ends the rest. */
export async function extendRest(queryClient: QueryClient, seconds?: number): Promise<void> {
  const { db } = await currentOffline();
  await restTimer(await loadActive(db)).extend(seconds);
  await saveRest(queryClient);
}

export async function skipRest(queryClient: QueryClient): Promise<void> {
  const { db } = await currentOffline();
  await restTimer(await loadActive(db)).skip();
  await saveRest(queryClient);
}

const bucket = (n: number, edges: number[], labels: string[]) => labels[edges.findIndex((e) => n < e)] ?? labels.at(-1)!;

/** Finish: queue the workout with `ended_at`. Records arrive with the server's answer. */
export async function finishWorkout(queryClient: QueryClient): Promise<void> {
  const { db, outbox } = await currentOffline();
  const current = await loadActive(db);
  if (!current) return;
  await restTimer(current).skip();
  timer = null;
  const endedAt = localInstant(new Date(clock()));
  if (current.sets.length > 0 || current.queued) await queueWorkout(outbox, { ...current, rest: null }, endedAt);
  await storeActive(db, null);
  const minutes = (clock() - Date.parse(current.started_at)) / 60_000;
  track('workout_completed', {
    sets_bucket: bucket(current.sets.length, [1, 6, 16, 31], ['0', '1-5', '6-15', '16-30', '31+']),
    duration_bucket: bucket(minutes, [15, 30, 60, 90], ['<15', '15-29', '30-59', '60-89', '90+']),
  });
  await changed(queryClient);
}

/** Throw the session away; if any of it reached the server, delete it there too. */
export async function discardWorkout(queryClient: QueryClient): Promise<void> {
  const { db, outbox } = await currentOffline();
  const current = await loadActive(db);
  if (!current) return;
  await restTimer(current).skip();
  timer = null;
  if (current.queued) await deleteWorkout(outbox, current.id);
  await storeActive(db, null);
  await changed(queryClient);
}

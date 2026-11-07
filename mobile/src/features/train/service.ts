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
  type GenerateOut, type Job, type Plan, type PlanSession, type Profile, type ProfileIn, type SavedProfile, type WeightIn,
  type WorkoutSetIn, fetchers, keys,
} from '@/api/endpoints';
import { newId } from '@/api/ids';
import { localInstant, timeZone } from '@/format/dates';
import i18n from '@/i18n';
import { currentOffline } from '@/offline';
import {
  type ActiveWorkout, deleteWorkout, loadActive, queueWorkout, renumber, storeActive,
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

/** Start a session (planned or free). A session already in progress is returned instead. */
export async function startWorkout(queryClient: QueryClient, session: PlanSession | null): Promise<ActiveWorkout> {
  const { db } = await currentOffline();
  const existing = await loadActive(db);
  if (existing) return existing;
  const workout: ActiveWorkout = {
    id: newId(clock()), plan_session_id: session?.id ?? null, started_at: localInstant(new Date(clock())),
    timezone: timeZone(), sets: [], rest: null, queued: false,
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

export interface SetEntry {
  exercise_id: string;
  reps: number;
  load_kg: number | null;
  rir: number | null;
}

/** Log a set and start the rest that follows it (`restSeconds` from the plan). */
export async function logSet(queryClient: QueryClient, entry: SetEntry, restSeconds: number | null): Promise<ActiveWorkout | null> {
  const set: WorkoutSetIn = { id: newId(clock()), exercise_id: entry.exercise_id, set_no: 1, reps: entry.reps,
                              load_kg: entry.load_kg, rir: entry.rir, is_warmup: false,
                              completed_at: localInstant(new Date(clock())) };
  const logged = await update(queryClient, (w) => ({ ...w, sets: [...w.sets, set] }));
  if (logged && restSeconds && restSeconds > 0) await startRest(queryClient, restSeconds);
  return logged;
}

export function editSet(queryClient: QueryClient, setId: string, change: Partial<Pick<WorkoutSetIn, 'reps' | 'load_kg' | 'rir'>>) {
  return update(queryClient, (w) => ({ ...w, sets: w.sets.map((s) => (s.id === setId ? { ...s, ...change } : s)) }));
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

export async function extendRest(queryClient: QueryClient): Promise<void> {
  const { db } = await currentOffline();
  await restTimer(await loadActive(db)).extend();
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

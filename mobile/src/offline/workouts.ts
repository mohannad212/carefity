// Workouts through the outbox (prd/08 §4.3: a session works fully offline). The session in
// progress lives on the phone, in the `kv` table, so it survives the app being killed; every
// change to it (a set logged, edited or removed, the finish) queues the whole workout as one
// `PUT /v1/workouts/{id}`. The outbox collapses a run of edits made offline into the one
// request that was never sent, so ten sets logged on a plane are one PUT when it lands.
import type { WorkoutIn, WorkoutSetIn } from '@/api/endpoints';

import type { SqlDb } from './db';
import type { Outbox } from './outbox';

export const ACTIVE_KEY = 'workout.active';

/** The rest timer, kept with the session: it must still be right after a restart. */
export interface RestState {
  /** When the rest ends (ms since the epoch). */
  ends_at: number;
  seconds: number;
  /** The scheduled local notification, so skipping or extending can cancel it. */
  notification_id: string | null;
}

/**
 * One exercise of the session as the user is doing it today: starts as the plan session's
 * prescription, and changes with "Replace", "Remove", "Add exercise" and "+ Add set" without
 * touching the plan. Kept on the phone only; the server sees the sets.
 */
export interface SessionExercise {
  /** Stable within the session: the plan exercise id, or a new id for one added or replaced. */
  key: string;
  exercise_id: string;
  name: string;
  /** Rows shown in the set table. */
  sets: number;
  rep_min: number;
  rep_max: number;
  /** null: no rest timer after its sets. */
  rest_seconds: number | null;
  load_kg_suggested: number | null;
  target_rir: number | null;
  notes: string[];
  /** The plan exercise it stands in for, so "replace in my plan" knows what to swap. */
  plan_exercise_id: string | null;
  /** Exercises sharing a number are a superset: done back to back, resting after the last. */
  superset?: number | null;
}

export interface ActiveWorkout {
  id: string;
  plan_session_id: string | null;
  /** RFC 3339 with the phone's offset. */
  started_at: string;
  timezone: string;
  sets: WorkoutSetIn[];
  /** Today's exercises; absent on a session started before this existed (then the plan's). */
  exercises?: SessionExercise[];
  rest: RestState | null;
  /** Whether a PUT has been queued: an untouched session is discarded without a request. */
  queued: boolean;
}

export async function loadActive(db: SqlDb): Promise<ActiveWorkout | null> {
  const row = await db.first<{ value: string }>('SELECT value FROM kv WHERE key = ?', [ACTIVE_KEY]);
  return row ? (JSON.parse(row.value) as ActiveWorkout) : null;
}

export async function storeActive(db: SqlDb, workout: ActiveWorkout | null): Promise<void> {
  if (!workout) {
    await db.run('DELETE FROM kv WHERE key = ?', [ACTIVE_KEY]);
    return;
  }
  await db.run('INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
               [ACTIVE_KEY, JSON.stringify(workout)]);
}

/** The request body; the outbox adds the `row_version` it was edited from. */
export function workoutBody(workout: ActiveWorkout, endedAt: string | null = null): Omit<WorkoutIn, 'row_version'> {
  return {
    plan_session_id: workout.plan_session_id,
    started_at: workout.started_at,
    ended_at: endedAt,
    timezone: workout.timezone,
    source: 'app',
    sets: workout.sets,
  };
}

export function queueWorkout(outbox: Outbox, workout: ActiveWorkout, endedAt: string | null = null): Promise<string | null> {
  return outbox.enqueue({ entity: 'workout', entityId: workout.id, method: 'PUT', path: `/v1/workouts/${workout.id}`,
                          body: { ...workoutBody(workout, endedAt) } });
}

export function deleteWorkout(outbox: Outbox, id: string): Promise<string | null> {
  return outbox.enqueue({ entity: 'workout', entityId: id, method: 'DELETE', path: `/v1/workouts/${id}` });
}

/** Sets renumbered per exercise in the order they were done (`set_no` starts at 1). */
export function renumber(sets: WorkoutSetIn[]): WorkoutSetIn[] {
  const counts = new Map<string, number>();
  return sets.map((s) => {
    const n = (counts.get(s.exercise_id) ?? 0) + 1;
    counts.set(s.exercise_id, n);
    return { ...s, set_no: n };
  });
}

/**
 * Plan sessions already done: finished workouts the phone has from the server, and finished
 * ones still waiting in the outbox (so a session done offline is ticked off at once).
 */
export async function doneSessionIds(db: SqlDb): Promise<Set<string>> {
  const done = new Set<string>();
  const cached = await db.all<{ data: string }>("SELECT data FROM entity_cache WHERE entity = 'workout'");
  for (const row of cached) {
    const w = JSON.parse(row.data) as { plan_session_id?: string | null; ended_at?: string | null };
    if (w.plan_session_id && w.ended_at) done.add(w.plan_session_id);
  }
  const queued = await db.all<{ body: string | null }>(
    "SELECT body FROM outbox WHERE entity = 'workout' AND method = 'PUT' AND state != 'failed'",
  );
  for (const row of queued) {
    const w = JSON.parse(row.body ?? '{}') as { plan_session_id?: string | null; ended_at?: string | null };
    if (w.plan_session_id && w.ended_at) done.add(w.plan_session_id);
  }
  return done;
}

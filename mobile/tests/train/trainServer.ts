// A fake `/v1` for training (prd/02 §5.3, §5.10), on top of the core-loop fake: the profile,
// weights, plan generation and activation (which sets the day's targets), exercise progress and
// `PUT /workouts` with row versions and personal records. Rules kept from the backend:
// `PROFILE_REQUIRED` names what is missing; a workout PUT with `row_version: null` creates and
// a number must match; a record is a best e1RM (Epley with RIR) beaten, not a first baseline.
import type { FetchLike } from '@/api/client';
import { localDate } from '@/format/dates';

import { json, problem } from '../api/fakeServer';
import { LogServer } from '../log/logServer';

export const SQUAT = '0190f000-0000-7000-8000-0000000000a1';
export const PUSH_UP = '0190f000-0000-7000-8000-0000000000a2';
export const SESSION_A = '0190f000-0000-7000-8000-0000000000b1';
export const SESSION_B = '0190f000-0000-7000-8000-0000000000b2';
const PLAN_ID = '0190f000-0000-7000-8000-0000000000c1';

interface StoredWorkout {
  id: string;
  row_version: number;
  plan_session_id: string | null;
  started_at: string;
  ended_at: string | null;
  sets: { id: string; exercise_id: string; set_no: number; reps: number; load_kg: number | null; rir: number | null }[];
}

export const LUNGE = '0190f000-0000-7000-8000-0000000000a3';
export const ROW = '0190f000-0000-7000-8000-0000000000a4';
const libraryExercise = (id: string, name: string, pattern: string, muscle: string, equipment: string[]) => ({
  id, slug: name.toLowerCase().replace(/ /g, '-'), name, pattern, primary_muscle: muscle, secondary_muscles: [], equipment,
  mechanic: 'compound', level: 'beginner', contraindicated_regions: [], is_bodyweight: equipment.length === 0,
  progression_next: null, regression_prev: null, instructions: [], media_key: null, licence: 'own',
});
export const LIBRARY = [
  { ...libraryExercise(SQUAT, 'Goblet squat', 'squat', 'quads', ['dumbbell']), media_key: 'fedb/Goblet_Squat',
    instructions: ['Hold a dumbbell at your chest.', 'Sit down between your heels.', 'Stand back up.'] },
  { ...libraryExercise(PUSH_UP, 'Push-up', 'horizontal_push', 'chest', []), contraindicated_regions: ['shoulder', 'wrist'] },
  { ...libraryExercise(LUNGE, 'Reverse lunge', 'squat', 'quads', ['dumbbell']), contraindicated_regions: ['knee'] },
  libraryExercise(ROW, 'Seated cable row', 'horizontal_pull', 'upper_back', ['cable']),
];

const e1rm = (load: number, reps: number, rir: number | null) => load * (1 + (reps + (rir ?? 0)) / 30);

export function planFixture(today: string = localDate()) {
  const exercise = (id: string, position: number, exerciseId: string, name: string, load: number | null, rest: number, min: number, max: number) => ({
    id, position, exercise_id: exerciseId, slug: name.toLowerCase().replace(/ /g, '-'), name, sets: 3, rep_min: min, rep_max: max,
    target_rir: 2, rest_seconds: rest, load_kg_suggested: load, notes: [],
  });
  return {
    id: PLAN_ID, status: 'active', kind: 'starter', template: { slug: 'full-body-3', version: 1, title: 'Full body, 3 days' },
    starts_on: today, ends_on: today, generated_by: 'engine', engine_version: '1.0.0', rationale: null,
    targets: { kcal: 2300, protein_g: 150, carbs_g: 260, fat_g: 70, fibre_g: 30, method: 'mifflin_st_jeor', goal_used: 'get_fit',
               realistic_target_date: null, notes: [] },
    warnings: [], supersedes_id: null, created_at: `${today}T08:00:00Z`, updated_at: `${today}T08:00:00Z`, row_version: 1,
    sessions: [
      { id: SESSION_A, week_no: 1, day_no: 1, scheduled_on: today, title: 'Full body A', is_deload: false,
        exercises: [exercise('0190f000-0000-7000-8000-0000000000d1', 1, SQUAT, 'Goblet squat', 16, 90, 8, 12),
                    exercise('0190f000-0000-7000-8000-0000000000d2', 2, PUSH_UP, 'Push-up', null, 60, 8, 15)] },
      { id: SESSION_B, week_no: 1, day_no: 3, scheduled_on: null, title: 'Full body B', is_deload: false,
        exercises: [exercise('0190f000-0000-7000-8000-0000000000d3', 1, SQUAT, 'Goblet squat', 16, 90, 8, 12)] },
    ],
  };
}

export class TrainServer extends LogServer {
  profile: Record<string, unknown> | null = null;
  profileRowVersion = 0;
  profilePuts: Record<string, unknown>[] = [];
  weights: { id: string; weight_kg: number }[] = [];
  plan: ReturnType<typeof planFixture> | null = null;
  draft: ReturnType<typeof planFixture> | null = null;
  generated: string[] = [];
  /** How many job reads answer "queued" before the plan is ready (Pro personalisation). */
  jobPolls = 0;
  jobFails = false;
  workouts = new Map<string, StoredWorkout>();
  workoutPuts: { key: string | undefined; body: StoredWorkout }[] = [];
  workoutDeletes: string[] = [];
  /** Recent sets per exercise, newest first (`GET /exercises/{id}/history`). */
  history = new Map<string, { completed_at: string; load_kg: number | null; reps: number; rir: number | null }[]>([
    [SQUAT, [{ completed_at: '2026-11-01T18:10:00Z', load_kg: 16, reps: 10, rir: 2 },
             { completed_at: '2026-11-01T18:05:00Z', load_kg: 16, reps: 9, rir: 2 },
             { completed_at: '2026-11-01T18:00:00Z', load_kg: 14, reps: 10, rir: 2 }]],
  ]);
  swaps: Record<string, unknown>[] = [];
  /** `GET /v1/me/injuries`. */
  injuries: { body_region: string; severity: string; resolved_on: string | null }[] = [];
  /** Whether the account may change its plan (swap-exercise). */
  pro = false;
  progress = new Map<string, { best: number | null; lastLoad: number | null; lastReps: number | null; sessions: number }>([
    [SQUAT, { best: 20, lastLoad: 16, lastReps: 10, sessions: 2 }],
  ]);

  /** Someone already set up: a profile, a weigh-in, a height and an active plan. */
  withPlan(): this {
    this.profile = profileOut({ goal: 'get_fit', experience: 'beginner', training_days_per_week: 3, session_minutes: 45,
                                training_location: 'gym', equipment: [], activity_level: 'light' }, 1);
    this.profileRowVersion = 1;
    this.weights.push({ id: 'w0', weight_kg: 80 });
    this.user = { ...this.user, height_cm: 175 } as typeof this.user;
    this.plan = planFixture();
    return this;
  }

  /** The core-loop routes; captured before this class's own `fetch` replaces it. */
  private readonly base: FetchLike = (this as LogServer).fetch;

  override readonly fetch: FetchLike = async (url, init) => {
    const u = new URL(url);
    const method = init.method ?? 'GET';
    const path = u.pathname;
    const training = /^\/v1\/(me\/profile|weights|plans|workouts|exercise-progress|exercises|jobs|me\/injuries)/.test(path);
    if (!training) return this.base(url, init);
    this.calls.push({ method, path });
    if (!this.online || this.unreachable(method, path)) throw new TypeError('Network request failed');
    const headers = init.headers as Record<string, string>;
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;

    if (method === 'GET' && path === '/v1/me/injuries') {
      return json(200, { injuries: this.injuries.map((i, n) => ({ id: `inj-${n}`, side: null, note: null, source: 'settings',
                                                                  started_on: null, ...i })) });
    }
    if (method === 'GET' && path === '/v1/me/profile') return this.profile ? json(200, this.profile) : problem(404, 'NOT_FOUND');
    if (method === 'PUT' && path === '/v1/me/profile') {
      this.profilePuts.push(body);
      if ((body.row_version ?? null) !== (this.profile ? this.profileRowVersion : null)) return problem(409, 'VERSION_CONFLICT');
      const before = this.profile?.goal;
      this.profileRowVersion += 1;
      const { row_version: _v, ...fields } = body as Record<string, unknown>;
      void _v;
      this.profile = profileOut(fields, this.profileRowVersion);
      return json(200, { profile: this.profile, plan_update_suggested: this.plan != null && before !== fields.goal });
    }
    if (method === 'PUT' && path.startsWith('/v1/weights/')) {
      const id = path.split('/').pop()!;
      this.weights.push({ id, weight_kg: body.weight_kg });
      return json(201, { weight: { id, ...body, local_date: localDate(), updated_at: new Date().toISOString(), external_id: null } });
    }
    if (method === 'POST' && path === '/v1/plans/generate') {
      const missing = [this.profile ? null : 'profile', (this.user as { height_cm?: number }).height_cm ? null : 'height_cm',
                       this.weights.length ? null : 'weight'].filter(Boolean);
      if (missing.length) return problem(422, 'PROFILE_REQUIRED', { missing });
      this.generated.push(body.reason);
      this.draft = { ...planFixture(), status: 'draft' };
      return json(202, { job_id: 'job-1', plan_id: this.draft.id });
    }
    if (method === 'POST' && /^\/v1\/plans\/[^/]+\/activate$/.test(path)) {
      if (!this.draft) return problem(409, 'PLAN_NOT_ACTIVATABLE', { status: 'active' });
      this.plan = { ...this.draft, status: 'active' };
      this.draft = null;
      return json(200, this.plan);
    }
    if (method === 'GET' && path.startsWith('/v1/jobs/')) {
      // A Pro plan is personalised in the background: "queued" for `jobPolls` reads.
      const status = this.jobPolls > 0 ? 'queued' : this.jobFails ? 'failed' : 'succeeded';
      this.jobPolls = Math.max(0, this.jobPolls - 1);
      return json(200, { id: 'job-1', kind: 'plan_generate', status, result: status === 'succeeded' ? { plan_id: PLAN_ID } : null,
                         error: null, poll_after_ms: 2000 });
    }
    if (method === 'GET' && path === '/v1/plans/active') return this.plan ? json(200, this.plan) : problem(404, 'NOT_FOUND');
    if (method === 'GET' && path === '/v1/exercise-progress') {
      return json(200, { progress: [...this.progress.entries()].map(([id, p]) => ({
        exercise_id: id, last_performed_at: '2026-11-01T18:00:00Z', last_top_load_kg: p.lastLoad, last_top_reps: p.lastReps,
        best_e1rm_kg: p.best, sessions_count: p.sessions })) });
    }
    if (method === 'GET' && path === '/v1/exercises') return json(200, { exercises: LIBRARY });
    if (method === 'GET' && /^\/v1\/exercises\/[^/]+\/history$/.test(path)) {
      const id = path.split('/')[3]!;
      return json(200, { exercise_id: id, sets: this.history.get(id) ?? [] });
    }
    if (method === 'POST' && path === '/v1/plans/active/swap-exercise') {
      this.swaps.push(body);
      if (!this.pro) return problem(403, 'PRO_REQUIRED');
      const to = LIBRARY.find((e) => e.id === body.replacement_exercise_id)!;
      for (const session of this.plan?.sessions ?? []) {
        session.exercises = session.exercises.map((e) => (e.id === body.plan_exercise_id
          ? { ...e, exercise_id: to.id, name: to.name, slug: to.slug } : e));
      }
      const row = this.plan!.sessions.flatMap((s) => s.exercises).find((e) => e.id === body.plan_exercise_id);
      return json(200, { plan_exercise: row });
    }
    if (method === 'PUT' && path.startsWith('/v1/workouts/')) {
      const id = path.split('/').pop()!;
      const existing = this.workouts.get(id);
      const sent = (body.row_version ?? null) as number | null;
      if ((sent == null && existing) || (sent != null && existing?.row_version !== sent)) {
        return problem(409, 'VERSION_CONFLICT', existing ? { current: this.workoutOut(existing) } : {});
      }
      const workout: StoredWorkout = { ...(body as StoredWorkout), id, row_version: (existing?.row_version ?? 0) + 1 };
      this.workoutPuts.push({ key: headers['Idempotency-Key'], body: { ...(body as StoredWorkout) } });
      this.workouts.set(id, workout);
      const updates = workout.ended_at ? this.records(workout) : [];
      return json(existing ? 200 : 201, { workout: this.workoutOut(workout), progress_updates: updates });
    }
    if (method === 'DELETE' && path.startsWith('/v1/workouts/')) {
      const id = path.split('/').pop()!;
      this.workoutDeletes.push(id);
      return this.workouts.delete(id) ? new Response(null, { status: 204 }) : problem(404, 'NOT_FOUND');
    }
    return problem(404, 'NOT_FOUND');
  };

  private records(workout: StoredWorkout) {
    const updates: { exercise_id: string; new_best_e1rm_kg: number | null }[] = [];
    for (const exerciseId of new Set(workout.sets.map((s) => s.exercise_id))) {
      const sets = workout.sets.filter((s) => s.exercise_id === exerciseId && s.load_kg != null);
      const best = Math.max(0, ...sets.map((s) => e1rm(s.load_kg!, s.reps, s.rir)));
      const before = this.progress.get(exerciseId);
      if (before?.best != null && best > before.best) updates.push({ exercise_id: exerciseId, new_best_e1rm_kg: Math.round(best * 10) / 10 });
      this.progress.set(exerciseId, { best: Math.max(best, before?.best ?? 0) || null, lastLoad: sets.at(-1)?.load_kg ?? null,
                                      lastReps: sets.at(-1)?.reps ?? null, sessions: (before?.sessions ?? 0) + 1 });
    }
    return updates;
  }

  workoutOut(w: StoredWorkout) {
    return { ...w, local_date: w.started_at.slice(0, 10), perceived_effort: null, notes: null, source: 'app',
             created_at: w.started_at, updated_at: w.started_at,
             sets: w.sets.map((s) => ({ ...s, is_warmup: false, completed_at: w.started_at })) };
  }

  /** The day's targets are the active plan's; none before there is one. */
  override day(date: string) {
    const day = super.day(date);
    const tg = this.plan?.targets;
    const targets = tg ? { kcal: tg.kcal, protein_g: tg.protein_g, carbs_g: tg.carbs_g, fat_g: tg.fat_g }
                       : { kcal: null, protein_g: null, carbs_g: null, fat_g: null };
    return { ...day, summary: { ...day.summary, targets: targets as unknown as typeof day.summary.targets } };
  }
}

function profileOut(fields: Record<string, unknown>, rowVersion: number) {
  return { target_weight_kg: null, target_date: null, training_weekdays: null, diet_pattern: null, coaching_style: 'balanced',
           equipment: [], ...fields, onboarding_completed: true, updated_at: '2026-11-04T10:00:00Z', row_version: rowVersion };
}

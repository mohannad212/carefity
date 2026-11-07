// A fake `/v1` for onboarding (prd/02 §5.4), on top of the coach fake: `GET /onboarding`, the
// chat (scripted streams), the two screening forms and their scoring, `POST /onboarding/complete`
// and the draft plan it asks for. Rules kept from the backend: completion needs both screenings
// (`409 CONFIRMATION_REQUIRED`); answers must be booleans for every question; PAR-Q+ is positive
// on any yes, the ED screen on two; `/me` says completed only after completion.
import type { FetchLike } from '@/api/client';

import { json, problem } from '../api/fakeServer';
import { CoachServer, type SendCall, sse } from '../coach/coachServer';
import { planFixture } from '../train/trainServer';

const FORMS = {
  parq_plus: {
    instrument: 'parq_plus', instrument_version: '2026-dev1', title: 'Physical activity readiness (PAR-Q+)',
    intro: 'Answer yes or no to each question.', disclaimer: 'Not medical advice.', dev_unreviewed: true,
    questions: [{ id: 'q1', text: 'Has your doctor ever said that you have a heart condition?' },
                { id: 'q2', text: 'Do you feel pain in your chest at rest?' }],
  },
  ed_screen: {
    instrument: 'ed_screen', instrument_version: '2026-dev1', title: 'Your relationship with food',
    intro: 'These questions help your coach keep your plan safe.', disclaimer: "This isn't a diagnosis.", dev_unreviewed: true,
    questions: [{ id: 'q1', text: 'After eating, do you ever try to get rid of the food?' },
                { id: 'q2', text: "Does it ever feel as if you can't stop eating once you've started?" },
                { id: 'q3', text: 'Do you worry a lot about your weight?' }],
  },
} as const;

export const FULL_DRAFT = {
  goal: 'build_muscle', experience: 'beginner', training_days_per_week: 4, session_minutes: 60, training_location: 'gym',
  activity_level: 'light', current_weight_kg: 72.5, target_weight_kg: null, equipment: null, diet_pattern: 'vegetarian',
  coaching_style: 'direct', injuries: [{ body_region: 'knee', side: 'left', severity: 'mild', note: 'Sore on deep squats' }],
  food_exclusions: [{ kind: 'allergy', item: 'Peanuts' }, { kind: 'dislike', item: 'Mushrooms' }],
};

export class OnboardingServer extends CoachServer {
  completed = false;
  draftProfile: Record<string, unknown> = {};
  missing = ['goal', 'experience', 'training_days_per_week', 'session_minutes', 'training_location', 'activity_level', 'current_weight_kg'];
  screenings: { instrument: string; instrument_version: string; answers: Record<string, unknown> }[] = [];
  completes: Record<string, unknown>[] = [];
  /** `plan_problem` instead of a plan. */
  planFails = false;
  /** A screening the server lost between the phone's last read and completion. */
  lostScreening: string | null = null;
  onboardingSends: SendCall[] = [];
  onOnboard: (call: SendCall) => Response = () => sse([
    ['message.accepted', { user_message: { id: 'u1', created_at: '2026-11-07T10:00:00Z' }, usage: { used: 1, limit: 60, bonus: 0 } }],
    ['delta', { text: 'Great.' }],
    ['message.completed', { assistant_message: { id: 'a1', created_at: '2026-11-07T10:00:01Z', role: 'assistant', content: 'Great.',
                                                 status: 'complete', actions: [] } }],
  ]);

  /** A brand-new account: no profile, no plan, nothing completed. */
  fresh(): this {
    this.plan = null;
    this.user = { ...this.user, height_cm: undefined } as typeof this.user;
    this.completed = false;
    return this;
  }

  override meOut() {
    return { ...super.meOut(), onboarding: { completed: this.completed, has_active_plan: this.plan != null } };
  }

  private readonly coachFetch: FetchLike = (this as CoachServer).fetch;

  override readonly fetch: FetchLike = async (url, init) => {
    const u = new URL(url);
    const method = init.method ?? 'GET';
    const path = u.pathname;
    const mine = path.startsWith('/v1/onboarding') || path.startsWith('/v1/screenings/') || path === '/v1/me/screenings'
                 || (method === 'GET' && /^\/v1\/plans\/[^/]+$/.test(path) && path !== '/v1/plans/active');
    if (!mine) return this.coachFetch(url, init);
    this.calls.push({ method, path });
    if (!this.online) throw new TypeError('Network request failed');
    const headers = Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>).map(([k, v]) => [k.toLowerCase(), v]));
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;

    if (method === 'GET' && path === '/v1/onboarding') {
      return json(200, { completed: this.completed, draft: this.draftProfile, missing: this.missing, user_messages: 0,
                         max_user_messages: 30, screenings_done: [...new Set(this.screenings.map((s) => s.instrument))].sort() });
    }
    if (method === 'POST' && path === '/v1/onboarding/messages') {
      const call = { key: headers['idempotency-key'], accept: headers.accept, content: body.content };
      this.onboardingSends.push(call);
      return this.onOnboard(call);
    }
    const screening = /^\/v1\/screenings\/(parq_plus|ed_screen)$/.exec(path);
    if (method === 'GET' && screening) return json(200, FORMS[screening[1] as keyof typeof FORMS]);
    if (method === 'POST' && path === '/v1/me/screenings') {
      const form = FORMS[body.instrument as keyof typeof FORMS];
      const ids = form.questions.map((q) => q.id);
      if (ids.some((id) => typeof body.answers[id] !== 'boolean') || Object.keys(body.answers).length !== ids.length) {
        return problem(422, 'VALIDATION_ERROR');
      }
      this.screenings.push(body);
      const yes = ids.filter((id) => body.answers[id]).length;
      if (body.instrument === 'parq_plus') {
        return json(201, yes > 0
          ? { result: 'refer', flags: ['parq_follow_up'], restrictions: [], message: 'Please check with a doctor first.', resources_url: null }
          : { result: 'clear', flags: [], restrictions: [], message: 'Nothing here stops you starting.', resources_url: null });
      }
      return json(201, yes >= 2
        ? { result: 'restricted', flags: ['ed_screen_positive'], restrictions: ['no_weight_loss_targets'],
            message: 'Your coach will focus on strength and how you feel.', resources_url: 'https://findahelpline.com' }
        : { result: 'clear', flags: [], restrictions: [], message: "Thanks. That's everything.", resources_url: null });
    }
    if (method === 'POST' && path === '/v1/onboarding/complete') {
      this.completes.push(body);
      if (this.lostScreening) {
        this.screenings = this.screenings.filter((x) => x.instrument !== this.lostScreening);
        this.lostScreening = null;
      }
      const done = new Set(this.screenings.map((s) => s.instrument));
      if (!done.has('parq_plus') || !done.has('ed_screen')) return problem(409, 'CONFIRMATION_REQUIRED', { confirm_field: 'screenings' });
      this.completed = true;
      const targets = { kcal: 2400, protein_g: 140, carbs_g: 280, fat_g: 75 };
      if (this.planFails) {
        return json(201, { plan_job_id: null, plan_id: null, plan_problem: { code: 'PLAN_VALIDATION_FAILED', details: {} },
                           restrictions: [], targets });
      }
      this.draft = { ...planFixture(), status: 'draft' };
      return json(201, { plan_job_id: 'job-1', plan_id: this.draft.id, plan_problem: null, restrictions: [], targets });
    }
    if (method === 'GET' && /^\/v1\/plans\/[^/]+$/.test(path)) {
      const id = path.split('/').pop();
      if (this.draft?.id === id) return json(200, this.draft);
      if (this.plan?.id === id) return json(200, this.plan);
      return problem(404, 'NOT_FOUND');
    }
    return problem(404, 'NOT_FOUND');
  };
}

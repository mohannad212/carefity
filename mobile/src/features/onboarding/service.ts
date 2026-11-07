// Onboarding after sign-up (prd/05 §9, prd/02 §5.4, M6 S10): the routes, the draft the chat
// fills, and the last step that writes everything (`POST /onboarding/complete`).
import type { QueryClient } from '@tanstack/react-query';

import { type ApiClient, api } from '@/api/client';
import { type Me, type Plan, type ProfileIn, type Schemas, keys } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { newId } from '@/api/ids';
import { updateMe } from '@/features/settings/service';
import { localInstant, timeZone } from '@/format/dates';

export type OnboardingStatus = Schemas['OnboardingStatusOut'];
export type ScreeningForm = Schemas['ScreeningFormOut'];
export type ScreeningResult = Schemas['ScreeningOut'];
export type Completed = Schemas['OnboardingCompleteOut'];
export type Instrument = Schemas['ScreeningIn']['instrument'];
export type InjuryDraft = Pick<Schemas['OnboardingInjuryIn'], 'body_region' | 'side' | 'severity' | 'note'>;
export type ExclusionDraft = Pick<Schemas['OnboardingExclusionIn'], 'kind' | 'item'>;

/** What the chat has learned so far (`update_profile_draft`); every field may be missing. */
export interface Draft {
  goal?: ProfileIn['goal'] | null;
  target_weight_kg?: number | null;
  target_date?: string | null;
  experience?: ProfileIn['experience'] | null;
  training_days_per_week?: number | null;
  session_minutes?: number | null;
  training_location?: ProfileIn['training_location'] | null;
  equipment?: ProfileIn['equipment'] | null;
  activity_level?: ProfileIn['activity_level'] | null;
  diet_pattern?: ProfileIn['diet_pattern'] | null;
  coaching_style?: ProfileIn['coaching_style'] | null;
  current_weight_kg?: number | null;
  injuries?: InjuryDraft[] | null;
  food_exclusions?: ExclusionDraft[] | null;
}

/** The order the forms come in (prd/08 §2). */
export const INSTRUMENTS: readonly Instrument[] = ['parq_plus', 'ed_screen'];

export const onboardingApi = {
  status: (client: ApiClient = api) => client.get<OnboardingStatus>('/v1/onboarding'),
  form: (instrument: Instrument, client: ApiClient = api) => client.get<ScreeningForm>(`/v1/screenings/${instrument}`),
  screen: (form: ScreeningForm, answers: Record<string, boolean>, client: ApiClient = api) =>
    client.request<ScreeningResult>('POST', '/v1/me/screenings', {
      body: { instrument: form.instrument, instrument_version: form.instrument_version, answers },
    }),
  plan: (id: string, client: ApiClient = api) => client.get<Plan>(`/v1/plans/${id}`),
  activate: (id: string, client: ApiClient = api) => client.request<Plan>('POST', `/v1/plans/${id}/activate`, { maxAttempts: 2 }),
};

/** Who sees onboarding: not completed and no plan. The M5 form never stamped completion, so an
 *  account set up through it has a plan and goes straight in. */
export function needsOnboarding(me: Me | undefined): boolean {
  const o = me?.onboarding as { completed?: boolean; has_active_plan?: boolean } | undefined;
  return o?.completed === false && o.has_active_plan === false;
}

/** The confirmed summary: the profile, the body basics and what the chat drafted, as kept. */
export interface Summary {
  profile: Omit<ProfileIn, 'row_version'>;
  heightCm: number;
  sex: 'female' | 'male' | null;
  weightKg: number;
  injuries: InjuryDraft[];
  foodExclusions: ExclusionDraft[];
}

/** The forms not done yet, in order. */
export function remaining(done: readonly string[]): Instrument[] {
  return INSTRUMENTS.filter((i) => !done.includes(i));
}

export type Finish =
  | { kind: 'done'; result: Completed }
  | { kind: 'screening'; instrument: Instrument };

/** Write everything: the body basics through `PATCH /me`, then `POST /onboarding/complete`.
 *  A form the server still wants (`409 CONFIRMATION_REQUIRED`) is sent back to. */
export async function finish(queryClient: QueryClient, summary: Summary, client: ApiClient = api): Promise<Finish> {
  const me = queryClient.getQueryData<Me>(keys.me);
  const change: { height_cm?: number; sex?: 'female' | 'male' | null } = {};
  if (summary.heightCm !== me?.user.height_cm) change.height_cm = summary.heightCm;
  if (summary.sex !== (me?.user.sex ?? null)) change.sex = summary.sex;
  if (Object.keys(change).length > 0) await updateMe(queryClient, change, client);
  try {
    const result = await client.request<Completed>('POST', '/v1/onboarding/complete', {
      maxAttempts: 2,
      body: {
        profile: summary.profile,
        injuries: summary.injuries.map((i) => ({ ...i, id: newId(), source: 'onboarding' })),
        food_exclusions: summary.foodExclusions.map((e) => ({ ...e, id: newId() })),
        weight: { id: newId(), weight_kg: summary.weightKg, measured_at: localInstant(), timezone: timeZone() },
      },
    });
    return { kind: 'done', result };
  } catch (error) {
    if (error instanceof ApiError && error.code === 'CONFIRMATION_REQUIRED') {
      const status = await onboardingApi.status(client);
      return { kind: 'screening', instrument: remaining(status.screenings_done)[0] ?? 'parq_plus' };
    }
    throw error;
  }
}

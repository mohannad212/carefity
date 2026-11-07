// Onboarding end to end in Jest (prd/05 §9, prd/08 §2, M6 S10): who lands on it; the chat
// filling the summary card live; "Skip to the form" pre-filled from the draft; both screening
// forms in the server's wording; completion, `409 CONFIRMATION_REQUIRED`, a Pro plan's job, a
// plan that couldn't be built; the plan reveal opening the app. The real navigator and client.
import { fireEvent, screen, within } from '@testing-library/react-native';

import { useOnboarding } from '@/features/onboarding/chat';
import { reveal } from '@/features/onboarding/PlanRevealScreen';
import type { SqlDb } from '@/offline/db';

import { problem } from '../api/fakeServer';
import { liveStream, sse } from '../coach/coachServer';
import { launch, press, settle, teardown } from '../coach/harness';
import { textScaling, touchTargets } from '../components/helpers';
import { memoryDb } from '../offline/mealServer';
import { FULL_DRAFT, OnboardingServer } from './onboardingServer';

const mockServer = { current: new OnboardingServer() };
const mockDb: { current: Promise<SqlDb> | null } = { current: null };

jest.mock('@/api/client', () => {
  const actual = jest.requireActual('@/api/client');
  return {
    ...actual,
    api: actual.createApiClient({
      baseUrl: 'https://api.test',
      fetch: (url: string, init: RequestInit) => mockServer.current.fetch(url, init),
      session: jest.requireActual('../api/fakeServer').memorySession('access-1', 'refresh-1'),
      device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.2.0' }),
      events: { signedOut: () => undefined, upgradeRequired: () => undefined, serviceAvailable: () => undefined },
      sleep: async () => undefined,
    }),
  };
});
jest.mock('@/offline/db', () => ({ ...jest.requireActual('@/offline/db'), appDb: () => mockDb.current }));

const server = () => mockServer.current;
const TITLE = "Let's set up your plan";
const accepted = ['message.accepted', { user_message: { id: 'u1', created_at: '2026-11-07T10:00:00Z' }, usage: { used: 1, limit: 60, bonus: 0 } }] as [string, unknown];
const completed = (content: string) => ['message.completed', { assistant_message: { id: `a-${content.length}`, created_at: '2026-11-07T10:00:01Z',
                                                                                   role: 'assistant', content, status: 'complete', actions: [] } }] as [string, unknown];

beforeEach(() => {
  mockServer.current = new OnboardingServer().withPlan().fresh();
  mockDb.current = memoryDb();
  useOnboarding.getState().reset();
  reveal.sleep = async () => undefined;
});

afterEach(teardown);

async function say(text: string) {
  await fireEvent.changeText(screen.getByLabelText('Message the coach'), text);
  await press('Send');
}

/** Answer every question of the screening on screen, by index: true is Yes. */
async function answer(values: boolean[]) {
  const yes = screen.getAllByRole('radio', { name: 'Yes' });
  const no = screen.getAllByRole('radio', { name: 'No' });
  for (const [i, v] of values.entries()) await fireEvent.press((v ? yes : no)[i]!);
  await press('Submit');
}

describe('G1: who sees onboarding', () => {
  it('a new account lands on the chat, with the AI disclosure and "Skip to the form"', async () => {
    await launch();
    expect(screen.getByText(TITLE)).toBeTruthy();
    expect(screen.getByText("You're chatting with an AI coach, not a doctor or a certified professional.")).toBeTruthy();
    expect(screen.getByText(/^Hi, I'm your AI coach\./)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Skip to the form' })).toBeTruthy();
    expect(screen.queryByText('Coach')).toBeNull(); // no tabs
  });

  it('an account with a plan from the M5 form, or a completed onboarding, lands on the app', async () => {
    mockServer.current = new OnboardingServer().withPlan(); // completed false, but a plan
    await launch();
    expect(screen.queryByText(TITLE)).toBeNull();
    expect(screen.getByText('Coach')).toBeTruthy();
    await teardown();

    mockServer.current = new OnboardingServer().withPlan().fresh();
    server().completed = true; // finished, but no plan was built
    await launch();
    expect(screen.queryByText(TITLE)).toBeNull();
    expect(screen.getByText('Coach')).toBeTruthy();
  });
});

describe('G2: the chat', () => {
  it('streams a reply and fills the summary card live; "Review my summary" once nothing is missing', async () => {
    await launch();
    const stream = liveStream();
    server().onOnboard = () => stream.response;
    await say('I want to build muscle');
    stream.send(...accepted);
    stream.send('status', { text: 'Updating your profile…' });
    await settle();
    expect(screen.getByText('Updating your profile…')).toBeTruthy();
    stream.send('profile_draft', { profile: { goal: 'build_muscle' },
                                   missing: ['experience', 'training_days_per_week', 'session_minutes', 'training_location',
                                             'activity_level', 'current_weight_kg'] });
    stream.send('delta', { text: 'Love that goal. How long have you trained?' });
    await settle();
    const card = within(screen.getByTestId('summary-card'));
    expect(card.getByText('Goal: Build muscle')).toBeTruthy();
    expect(card.getByText(/^Still to cover: Experience, Training days/)).toBeTruthy();
    expect(screen.getByText('Love that goal. How long have you trained?')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Review my summary' })).toBeNull();
    stream.send(...completed('Love that goal. How long have you trained?'));
    stream.close();
    await settle();

    server().onOnboard = () => sse([accepted, ['profile_draft', { profile: FULL_DRAFT, missing: [] }], ['delta', { text: 'All set.' }],
                                    completed('All set.')]);
    await say('About a year, 4 days, an hour, at the gym. I weigh 72.5.');
    expect(card.getByText('Training days: 4 days a week')).toBeTruthy();
    expect(card.getByText('Injuries: Knee')).toBeTruthy();
    expect(card.getByText('Foods to avoid: Peanuts, Mushrooms')).toBeTruthy();
    expect(card.queryByText(/^Still to cover/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Review my summary' })).toBeTruthy();
    expect(server().onboardingSends.map((s) => s.accept)).toEqual(['text/event-stream', 'text/event-stream']);
  });

  it('COACH_UNAVAILABLE leaves "Tap to retry" (same key) and offers the form', async () => {
    await launch();
    server().onOnboard = () => problem(503, 'COACH_UNAVAILABLE', { quota_refunded: false });
    await say('Hi');
    expect(screen.getByText('Your coach is temporarily unavailable.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Use the form' })).toBeTruthy();
    server().onOnboard = () => sse([accepted, ['delta', { text: 'Hello!' }], completed('Hello!')]);
    await press('Tap to retry');
    expect(screen.getByText('Hello!')).toBeTruthy();
    const [first, second] = server().onboardingSends;
    expect(second!.key).toBe(first!.key);
  });

  it('the 30-message limit sends the person to the form', async () => {
    await launch();
    server().onOnboard = () => problem(429, 'QUOTA_EXHAUSTED', { feature: 'onboarding_message', reason: 'onboarding_limit', used: 30,
                                                                  limit: 30, bonus: 0, resets_at: null, options: ['skip_to_form'] });
    await say('One more thing');
    expect(screen.getByText(/We've talked a lot already/)).toBeTruthy();
    expect(screen.queryByLabelText('Message the coach')).toBeNull();
    await press('Use the form');
    expect(await screen.findByText('Your summary')).toBeTruthy();
  });
});

describe('G3: the summary form', () => {
  it('"Skip to the form" is pre-filled from GET /onboarding; drafted injuries and foods can be removed', async () => {
    server().draftProfile = FULL_DRAFT;
    server().missing = [];
    useOnboarding.setState({ missing: null });
    await launch();
    await press('Skip to the form');
    await screen.findByText('Your summary');
    expect(screen.getByRole('radio', { name: 'Build muscle' }).props.accessibilityState).toMatchObject({ checked: true });
    expect(screen.getByRole('radio', { name: 'Vegetarian' }).props.accessibilityState).toMatchObject({ checked: true });
    expect(screen.getByLabelText('Weight today (kg)').props.value).toBe('72.5');
    expect(screen.getByText('Knee (mild)')).toBeTruthy();
    expect(screen.getByText('Sore on deep squats')).toBeTruthy();
    await press('Remove: Mushrooms (dislike)');
    expect(screen.queryByText('Mushrooms (dislike)')).toBeNull();
    expect(screen.getByText('Peanuts (allergy)')).toBeTruthy();
  });

  it('explains a missing height and weight before anything is sent', async () => {
    await launch();
    await press('Skip to the form');
    await screen.findByText('Your summary');
    await press('Continue');
    expect(screen.getByText('Enter a height between 100 and 250 cm.')).toBeTruthy();
    expect(screen.getByText('We need your weight once to work out your targets.')).toBeTruthy();
    expect(server().calls.filter((c) => c.path.startsWith('/v1/screenings') || c.path === '/v1/onboarding/complete')).toEqual([]);
  });
});

async function fillForm() {
  await screen.findByText('Your summary');
  await fireEvent.changeText(screen.getByLabelText('Height (cm)'), '178');
  if (!screen.getByLabelText('Weight today (kg)').props.value) await fireEvent.changeText(screen.getByLabelText('Weight today (kg)'), '72,5');
  await press('Continue');
}

describe('G4: the screening forms', () => {
  it("shows the server's exact wording, needs every answer, and shows the result", async () => {
    await launch();
    await press('Skip to the form');
    await fillForm();
    expect(await screen.findByText('Physical activity readiness (PAR-Q+)')).toBeTruthy();
    expect(screen.getByTestId('screening-dev')).toBeTruthy();
    expect(screen.getByText('1. Has your doctor ever said that you have a heart condition?')).toBeTruthy();
    expect(screen.getByText('2. Do you feel pain in your chest at rest?')).toBeTruthy();
    await press('Submit');
    expect(screen.getByText('Answer every question to continue.')).toBeTruthy();
    expect(server().screenings).toEqual([]);

    await answer([false, false]);
    expect(server().screenings).toEqual([{ instrument: 'parq_plus', instrument_version: '2026-dev1', answers: { q1: false, q2: false } }]);
    expect(screen.getByText('Nothing here stops you starting.')).toBeTruthy();
    await press('Continue');

    expect(await screen.findByText('Your relationship with food')).toBeTruthy();
    await answer([true, true, false]);
    expect(server().screenings[1]).toEqual({ instrument: 'ed_screen', instrument_version: '2026-dev1', answers: { q1: true, q2: true, q3: false } });
    expect(screen.getByText('Your coach will focus on strength and how you feel.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Find support' })).toBeTruthy();
  });
});

describe('G5: completion and the plan reveal', () => {
  it('chat → summary → both forms → complete → reveal → Start my plan → Today', async () => {
    await launch();
    server().onOnboard = () => sse([accepted, ['profile_draft', { profile: FULL_DRAFT, missing: [] }], ['delta', { text: 'Done.' }],
                                    completed('Done.')]);
    await say('Build muscle, 4 days, gym, 72.5 kg, knee is sore, allergic to peanuts');
    await press('Review my summary');
    await fillForm();
    await screen.findByText('Physical activity readiness (PAR-Q+)');
    await answer([false, false]);
    await press('Continue');
    await screen.findByText('Your relationship with food');
    await answer([false, false, false]);
    await press('Continue');

    expect(server().patches).toEqual([expect.objectContaining({ height_cm: 178 })]);
    const [body] = server().completes as { profile: Record<string, unknown>; injuries: Record<string, unknown>[];
                                           food_exclusions: Record<string, unknown>[]; weight: Record<string, unknown> }[];
    expect(body!.profile).toMatchObject({ goal: 'build_muscle', experience: 'beginner', training_days_per_week: 4, session_minutes: 60,
                                          training_location: 'gym', activity_level: 'light', diet_pattern: 'vegetarian',
                                          coaching_style: 'direct', equipment: [] });
    expect(body!.injuries).toEqual([{ body_region: 'knee', side: 'left', severity: 'mild', note: 'Sore on deep squats',
                                      source: 'onboarding', id: expect.stringMatching(/^[0-9a-f-]{36}$/) }]);
    expect(body!.food_exclusions.map((f) => f.item)).toEqual(['Peanuts', 'Mushrooms']);
    expect(body!.weight).toMatchObject({ weight_kg: 72.5, timezone: expect.any(String), measured_at: expect.any(String) });

    expect(await screen.findByText('Your plan')).toBeTruthy();
    expect(screen.getByText('Full body, 3 days')).toBeTruthy();
    expect(screen.getByText('Full body A · 2 exercises')).toBeTruthy();
    await press('Start my plan');
    expect(server().calls.some((c) => c.method === 'POST' && /\/v1\/plans\/[^/]+\/activate$/.test(c.path))).toBe(true);
    expect(screen.queryByText('Your plan')).toBeNull();
    expect(screen.getByText('Coach')).toBeTruthy(); // the tabs
  });

  it('409 CONFIRMATION_REQUIRED goes back to the form the server is missing', async () => {
    await launch();
    await press('Skip to the form');
    await fillForm();
    await screen.findByText('Physical activity readiness (PAR-Q+)');
    await answer([false, false]);
    await press('Continue');
    await screen.findByText('Your relationship with food');
    await answer([false, false, false]);
    server().lostScreening = 'ed_screen';
    await press('Continue');
    expect(server().completes).toHaveLength(1);
    expect(await screen.findByText('1. After eating, do you ever try to get rid of the food?')).toBeTruthy();
    await answer([false, false, false]);
    await press('Continue');
    expect(server().completes).toHaveLength(2);
    expect(await screen.findByText('Start my plan')).toBeTruthy();
  });

  it("follows a Pro plan's job until the plan exists", async () => {
    server().entitlement = { ...server().entitlement, tier: 'pro', status: 'active' };
    server().jobPolls = 2;
    await launch();
    await press('Skip to the form');
    await fillForm();
    await screen.findByText('Physical activity readiness (PAR-Q+)');
    await answer([false, false]);
    await press('Continue');
    await screen.findByText('Your relationship with food');
    await answer([false, false, false]);
    await press('Continue');
    expect(await screen.findByText('Start my plan')).toBeTruthy();
    expect(server().calls.filter((c) => c.path === '/v1/jobs/job-1').length).toBe(3);
  });

  it('a plan that could not be built is explained and still opens the app', async () => {
    server().planFails = true;
    await launch();
    await press('Skip to the form');
    await fillForm();
    await screen.findByText('Physical activity readiness (PAR-Q+)');
    await answer([false, false]);
    await press('Continue');
    await screen.findByText('Your relationship with food');
    await answer([false, false, false]);
    await press('Continue');
    expect(await screen.findByTestId('reveal-problem')).toHaveTextContent(/couldn't build a plan yet/);
    await press('Open Carefity');
    expect(screen.getByText('Coach')).toBeTruthy();
  });
});

const small = () => touchTargets(screen).filter((t) => t.label !== undefined && (t.height < 44 || (t.width > 0 && t.width < 44)));
const unscalable = () => textScaling(screen).filter((x) => x.allow === false || (typeof x.max === 'number' && x.max < 2));

describe('G6: accessibility', () => {
  it('the chat (with a failed reply), the summary form, a screening form and the plan reveal', async () => {
    server().draftProfile = FULL_DRAFT;
    await launch();
    server().onOnboard = () => problem(503, 'COACH_UNAVAILABLE');
    await say('Hi');
    expect(screen.getByRole('button', { name: 'Tap to retry' })).toBeTruthy();
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);

    await press('Skip to the form');
    await screen.findByText('Your summary');
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
    await fillForm();

    await screen.findByText('Physical activity readiness (PAR-Q+)');
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
    await answer([false, false]);
    await press('Continue');
    await screen.findByText('Your relationship with food');
    await answer([false, false, false]);
    await press('Continue');
    await screen.findByText('Start my plan');
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
  });
});

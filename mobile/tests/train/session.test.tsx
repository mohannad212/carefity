// Training end to end in Jest (prd/08 §4.3, M5 S7): the profile form building the first plan,
// then a workout done fully offline (suggested loads, steppers, the rest timer and its
// notification, a removed set, the finish), synced later as few requests as the outbox allows,
// with the record celebrated when the server answers. The real navigator, outbox and SQLite;
// only the server is fake.
import '@/i18n';

import React from 'react';
import { NavigationContainer } from '@react-navigation/native';
import { QueryClient, QueryClientProvider, onlineManager } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react-native';
import * as Notifications from 'expo-notifications';

import { useAuth } from '@/features/auth/store';
import { useLog } from '@/features/log/store';
import { useTrain } from '@/features/train/store';
import { RootNavigator } from '@/navigation/RootNavigator';
import { currentOffline, startOffline, stopOffline } from '@/offline';
import type { SqlDb } from '@/offline/db';
import { ACTIVE_KEY } from '@/offline/workouts';
import { ThemeProvider } from '@/theme';

import { touchTargets } from '../components/helpers';
import { memoryDb } from '../offline/mealServer';
import { LUNGE, SESSION_A, SQUAT, TrainServer } from './trainServer';

const mockServer = { current: new TrainServer() };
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

let queryClient: QueryClient;

const press = async (name: string | RegExp) => {
  await fireEvent.press(await screen.findByRole('button', { name }));
};
const settle = () => act(async () => { for (let i = 0; i < 8; i += 1) await new Promise((r) => setTimeout(r, 0)); });

async function launch() {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  useAuth.getState().setStatus('signedIn');
  await startOffline(queryClient);
  await render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider scheme="light">
        <NavigationContainer>
          <RootNavigator />
        </NavigationContainer>
      </ThemeProvider>
    </QueryClientProvider>,
  );
  await settle();
}

const openTrain = async () => {
  await fireEvent.press(screen.getByText('Train'));
  await settle();
};

const syncNow = () => act(async () => {
  const { outbox, engine } = await currentOffline();
  await outbox.wake();
  await engine.syncNow();
});

beforeEach(() => {
  mockServer.current = new TrainServer();
  mockDb.current = memoryDb();
  useLog.setState({ drafts: {}, sheetOpen: false });
  useTrain.setState({ records: [], rebuildSuggested: false });
  jest.mocked(Notifications.scheduleNotificationAsync).mockClear();
  jest.mocked(Notifications.cancelScheduledNotificationAsync).mockClear();
});

afterEach(async () => {
  onlineManager.setOnline(true);
  await stopOffline();
  queryClient.clear();
});

it('the profile form builds the first plan, and Today takes its targets', async () => {
  await launch();
  expect(screen.getByText('Your calorie target appears once your plan is set.')).toBeTruthy();
  await openTrain();
  await press('Set up my plan');
  await settle();
  await fireEvent.press(screen.getByRole('radio', { name: 'Build muscle' }));
  await press('More Training days a week');
  await fireEvent.changeText(screen.getByLabelText('Height (cm)'), '175');
  await press('Save and build my plan');
  await settle();
  expect(screen.getByText('We need your weight once to work out your targets.')).toBeTruthy(); // nothing sent yet
  expect(mockServer.current.profilePuts).toHaveLength(0);

  await fireEvent.changeText(screen.getByLabelText('Weight today (kg)'), '81,5');
  await press('Save and build my plan');
  await settle();
  expect(mockServer.current.patches.at(-1)).toMatchObject({ height_cm: 175 });
  expect(mockServer.current.weights).toEqual([expect.objectContaining({ weight_kg: 81.5 })]);
  expect(mockServer.current.profilePuts).toEqual([expect.objectContaining({
    goal: 'build_muscle', training_days_per_week: 4, session_minutes: 45, training_location: 'gym', row_version: null,
  })]);
  expect(mockServer.current.generated).toEqual(['onboarding']);
  // Back on Train with the plan, its targets and the next session.
  expect(await screen.findByText('Full body, 3 days')).toBeTruthy();
  expect(screen.getByLabelText('2,300 kcal · protein 150 g · carbs 260 g · fat 70 g')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Start Full body A' })).toBeTruthy();

  await fireEvent.press(screen.getByText('Today'));
  await settle();
  expect(screen.getByRole('progressbar', { name: '2,300 kilocalories left of 2,300' })).toBeTruthy();
  expect(screen.getByText("Today's workout")).toBeTruthy();
});

it('PROFILE_REQUIRED says what is missing', async () => {
  mockServer.current.withPlan();
  mockServer.current.plan = null;
  mockServer.current.weights = [];
  await launch();
  await openTrain();
  await press('Build my plan');
  await settle();
  expect(screen.getByText('We still need your weight to build the plan.')).toBeTruthy();
});

const value = (label: string) => screen.getByLabelText(label).props.value as string;
const placeholder = (label: string) => screen.getByLabelText(label).props.placeholder as string;

it('a workout done offline: the set table, the rest timer, an undone set; synced later, the record celebrated', async () => {
  mockServer.current.withPlan();
  await launch();
  mockServer.current.online = false; // the gym has no signal
  await act(async () => { onlineManager.setOnline(false); });

  await press('Start workout'); // from Today's card
  await settle();
  expect(await screen.findByRole('header', { name: 'Full body A' })).toBeTruthy();
  expect(screen.getByRole('header', { name: 'Goblet squat' })).toBeTruthy();
  expect(screen.getByText('8–12 reps · Rest 1:30')).toBeTruthy();
  expect(screen.getByText(/Offline\. Every set is saved/)).toBeTruthy();
  // No history offline: an empty row takes the plan's suggestion and the bottom of the range.
  expect(placeholder('Goblet squat, set 1 weight in kg')).toBe('16');
  expect(placeholder('Goblet squat, set 1 reps')).toBe('8');

  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' })); // 8 × 16 kg
  await settle();
  expect(value('Goblet squat, set 1 weight in kg')).toBe('16');
  expect(value('Goblet squat, set 1 reps')).toBe('8');
  expect(screen.getByRole('checkbox', { name: 'Undo Goblet squat set 1' })).toBeTruthy();
  // The rest starts by itself, with a notification for its end (sound and banner from the OS).
  expect(within(screen.getByTestId('rest-panel')).getByText('1:30')).toBeTruthy();
  expect(Notifications.scheduleNotificationAsync).toHaveBeenLastCalledWith(expect.objectContaining({
    content: expect.objectContaining({ title: 'Rest over', sound: 'default' }),
    trigger: expect.objectContaining({ type: 'timeInterval', seconds: 90 }),
  }));
  await press('+15 s');
  await settle();
  expect(within(screen.getByTestId('rest-panel')).getByText('1:45')).toBeTruthy();
  await press('Skip rest');
  await settle();
  expect(Notifications.cancelScheduledNotificationAsync).toHaveBeenCalledWith('notification-1');
  expect(screen.queryByTestId('rest-panel')).toBeNull();

  await fireEvent.changeText(screen.getByLabelText('Goblet squat, set 2 weight in kg'), '18,5');
  await fireEvent.changeText(screen.getByLabelText('Goblet squat, set 2 reps'), '10');
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 2' }));
  await settle();
  expect(placeholder('Goblet squat, set 3 weight in kg')).toBe('18.5'); // the set before carries over
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 3' }));
  await settle();
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Undo Goblet squat set 2' }));
  await settle();
  expect(value('Goblet squat, set 2 weight in kg')).toBe('18.5'); // the third, renumbered
  expect(screen.queryByRole('checkbox', { name: 'Undo Goblet squat set 3' })).toBeNull();
  expect(screen.getByLabelText('Volume: 313 kg')).toBeTruthy(); // 16 × 8 + 18.5 × 10

  await press('Finish');
  await press('Save workout');
  await settle();
  expect(mockServer.current.workoutPuts).toHaveLength(0);

  // Five changes, two requests: the first PUT was tried (so it can't change under its key); every
  // later edit collapsed into the one behind it, which carries the finish.
  const { outbox, db } = await currentOffline();
  const ops = await outbox.ops('workout');
  expect(ops).toHaveLength(2);
  const last = JSON.parse(ops[1]!.body!);
  expect(last).toMatchObject({ plan_session_id: SESSION_A, ended_at: expect.any(String), row_version: null });
  expect(last.sets.map((s: { set_no: number; reps: number; load_kg: number }) => [s.set_no, s.reps, s.load_kg]))
    .toEqual([[1, 8, 16], [2, 10, 18.5]]);
  expect(await db.first('SELECT value FROM kv WHERE key = ?', [ACTIVE_KEY])).toBeNull();

  mockServer.current.online = true;
  await act(async () => { onlineManager.setOnline(true); });
  await syncNow();
  await settle();
  expect(mockServer.current.workoutPuts.map((p) => [p.body.row_version ?? null, p.body.ended_at != null]))
    .toEqual([[null, false], [1, true]]); // the second moved up to the version the first created
  expect(new Set(mockServer.current.workoutPuts.map((p) => p.key)).size).toBe(2);
  expect(mockServer.current.workouts.size).toBe(1);
  // 18.5 × 10 @ unknown RIR beats the best e1RM of 20 kg.
  expect(await screen.findByText('New personal record')).toBeTruthy();
  expect(screen.getByText('Goblet squat: estimated best 24.7 kg')).toBeTruthy();
  await press('Nice');
  await settle();
  expect(useTrain.getState().records).toEqual([]);
  expect(mockServer.current.progress.get(SQUAT)?.best).toBeCloseTo(24.67, 1);
});

it('PREVIOUS shows the last session set by set, and an empty row logs it', async () => {
  mockServer.current.withPlan();
  await launch();
  await press('Start workout');
  await settle();
  expect(screen.getByLabelText('Goblet squat, set 1 last time: 14 kg × 10')).toBeTruthy();
  expect(screen.getByLabelText('Goblet squat, set 2 last time: 16 kg × 9')).toBeTruthy();
  expect(screen.getByLabelText('Goblet squat, set 3 last time: 16 kg × 10')).toBeTruthy();
  expect(placeholder('Goblet squat, set 2 weight in kg')).toBe('16');
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' }));
  await settle();
  expect(mockServer.current.workoutPuts.at(-1)!.body.sets.map((s) => [s.reps, s.load_kg])).toEqual([[10, 14]]);
});

it("today's workout changes without touching the plan: replace, add, remove, add a set", async () => {
  mockServer.current.withPlan();
  await launch();
  await press('Start workout');
  await settle();

  await press('Goblet squat options');
  await press('Replace for today');
  await settle();
  expect(await screen.findByRole('header', { name: 'Replace exercise' })).toBeTruthy();
  expect(screen.getByRole('header', { name: 'Similar' })).toBeTruthy(); // same movement pattern first
  await press('Reverse lunge');
  await settle();
  expect(screen.getByRole('header', { name: 'Reverse lunge' })).toBeTruthy();
  expect(screen.queryByRole('header', { name: 'Goblet squat' })).toBeNull();
  expect(screen.getByText('8–12 reps · Rest 1:30')).toBeTruthy(); // the prescription kept

  await press('Add exercise');
  await settle();
  await fireEvent.changeText(screen.getByLabelText('Search exercises'), 'row');
  await press('Seated cable row');
  await settle();
  expect(screen.getByRole('header', { name: 'Seated cable row' })).toBeTruthy();

  await press('Push-up options');
  await press('Remove exercise');
  await press('Remove from today');
  await settle();
  expect(screen.queryByRole('header', { name: 'Push-up' })).toBeNull();

  await fireEvent.press(screen.getAllByRole('button', { name: 'Add set' })[0]!);
  await settle();
  expect(screen.getByLabelText('Reverse lunge, set 4 reps')).toBeTruthy();
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Reverse lunge set 4' }));
  await settle();
  expect(mockServer.current.workoutPuts.at(-1)!.body.sets.map((s) => s.exercise_id)).toEqual([LUNGE]);
  expect(mockServer.current.swaps).toEqual([]); // the plan is untouched
  expect(mockServer.current.plan!.sessions[0]!.exercises.map((e) => e.name)).toEqual(['Goblet squat', 'Push-up']);
});

it('Train lists each day with its exercises; replacing one in the plan is Pro', async () => {
  mockServer.current.withPlan();
  await launch();
  await openTrain();
  expect(screen.getByText('Week 1 · This week')).toBeTruthy();
  expect(screen.getAllByRole('button', { name: 'Goblet squat, 3 × 8–12 reps' })).toHaveLength(2); // both days
  await fireEvent.press(screen.getAllByRole('button', { name: 'Goblet squat, 3 × 8–12 reps' })[0]!);
  await settle();
  expect(await screen.findByRole('header', { name: 'Replace in your plan' })).toBeTruthy();
  await press('Reverse lunge');
  await settle();
  expect(screen.getByText(/Changing your plan is part of Pro/)).toBeTruthy();

  mockServer.current.pro = true;
  await press('Reverse lunge');
  await settle();
  expect(mockServer.current.swaps.at(-1)).toMatchObject({ replacement_exercise_id: LUNGE, reason: 'preference' });
  expect(await screen.findAllByRole('button', { name: 'Reverse lunge, 3 × 8–12 reps' })).toHaveLength(1);
});

it('a session survives leaving the screen; discarding one that reached the server deletes it there', async () => {
  mockServer.current.withPlan();
  await launch();
  await openTrain();
  await press('Start Full body A');
  await settle();
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' }));
  await settle();
  expect(mockServer.current.workoutPuts).toHaveLength(1); // online: sent at once, ended_at null
  await press('Close');
  await settle();
  await press('Resume your workout');
  await settle();
  expect(screen.getByRole('checkbox', { name: 'Undo Goblet squat set 1' })).toBeTruthy();

  await press('Discard workout');
  await press('Discard');
  await settle();
  expect(mockServer.current.workoutDeletes).toHaveLength(1);
  expect(mockServer.current.workouts.size).toBe(0);
  expect(screen.getByRole('button', { name: 'Start Full body A' })).toBeTruthy();
});

it('a session discarded before any set sends nothing', async () => {
  mockServer.current.withPlan();
  await launch();
  await press('Start workout');
  await settle();
  await press('Discard workout');
  await press('Discard');
  await settle();
  await waitFor(() => expect(screen.getByText("Today's workout")).toBeTruthy());
  expect(mockServer.current.calls.filter((c) => c.path.startsWith('/v1/workouts'))).toEqual([]);
});

it('a done set edited in place updates the volume as you type', async () => {
  {
    mockServer.current.withPlan();
    await launch();
    await press('Start workout');
    await settle();
    await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' }));
    await settle();
    expect(screen.getByLabelText('Volume: 140 kg')).toBeTruthy(); // 14 × 10, last session's first set
    await fireEvent.changeText(screen.getByLabelText('Goblet squat, set 1 weight in kg'), '20');
    await act(async () => { await new Promise((r) => setTimeout(r, 450)); }); // the save waits for typing to pause
    await settle();
    expect(screen.getByLabelText('Volume: 200 kg')).toBeTruthy(); // no untick, no keyboard close
  }
});

it('set types: a warm-up shows W and stays out of the volume; a done set can become a drop set', async () => {
  mockServer.current.withPlan();
  await launch();
  await press('Start workout');
  await settle();
  await press('Goblet squat, set 1: Normal. Change the set type');
  await fireEvent.press(screen.getByRole('radio', { name: 'Warm-up' }));
  await settle();
  expect(screen.getByRole('button', { name: 'Goblet squat, set 1: Warm-up. Change the set type' })).toBeTruthy();
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' }));
  await settle();
  expect(screen.getByLabelText('Volume: 0 kg')).toBeTruthy();
  // The next working set is numbered 1.
  expect(screen.getByRole('button', { name: 'Goblet squat, set 2: Normal. Change the set type' })).toHaveTextContent('1');
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 2' }));
  await settle();
  await press('Goblet squat, set 2: Normal. Change the set type');
  await fireEvent.press(screen.getByRole('radio', { name: 'Drop set' }));
  await settle();
  const sets = mockServer.current.workoutPuts.at(-1)!.body.sets as unknown as { set_type: string; is_warmup: boolean }[];
  expect(sets.map((s) => [s.set_type, s.is_warmup])).toEqual([['warmup', true], ['drop', false]]);
});

it('a superset rests only after the round, and the rest can be shortened', async () => {
  mockServer.current.withPlan();
  await launch();
  await press('Start workout');
  await settle();
  await press('Goblet squat options');
  await press('Superset with…');
  await press('Push-up');
  await settle();
  expect(screen.getAllByText('Superset 1')).toHaveLength(2);
  expect(screen.getByText('8–12 reps · Rest after the superset')).toBeTruthy();
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' }));
  await settle();
  expect(screen.queryByTestId('rest-panel')).toBeNull(); // straight on to the push-ups
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Push-up set 1' }));
  await settle();
  expect(within(screen.getByTestId('rest-panel')).getByText('1:00')).toBeTruthy(); // Push-up's 60 s
  await press('−15 s');
  await settle();
  expect(within(screen.getByTestId('rest-panel')).getByText('0:45')).toBeTruthy();

  await press('Push-up options');
  await press('Remove from superset');
  await settle();
  expect(screen.queryByText('Superset 1')).toBeNull(); // a superset of one is no superset
});

it('the picker hides exercises a moderate or severe injury rules out, and cautions on mild ones', async () => {
  mockServer.current.withPlan();
  mockServer.current.injuries = [{ body_region: 'knee', severity: 'severe', resolved_on: null },
                                 { body_region: 'wrist', severity: 'mild', resolved_on: null },
                                 { body_region: 'shoulder', severity: 'severe', resolved_on: '2020-01-01' }]; // resolved
  await launch();
  await press('Start workout');
  await settle();
  await press('Add exercise');
  await settle();
  expect(screen.queryByText('Reverse lunge')).toBeNull(); // knee, severe
  expect(screen.getByText('1 exercise is hidden because of an injury you told us about.')).toBeTruthy();
  expect(screen.getByText('Push-up')).toBeTruthy(); // the resolved shoulder injury doesn't count
  expect(screen.getByText('Careful: works your wrist. Stop if it hurts.')).toBeTruthy();
});

it('tapping an exercise opens its looping demo and steps', async () => {
  mockServer.current.withPlan();
  await launch();
  await openTrain();
  await press('Start Full body A');
  await settle();
  await press('How to do Goblet squat');
  await settle();
  expect(screen.getByTestId('exercise-demo')).toBeTruthy();
  expect(screen.getByText('Sit down between your heels.')).toBeTruthy();
});

// Heights the style check sees; widths set by layout (tabs, chips) it can't.
const small = () => touchTargets(screen).filter((t) => t.label !== undefined && !String(t.label).includes(', tab, ')
                                                       && (t.height < 44 || (t.width > 0 && t.width < 44)));

it('every control on Train, the profile form and the session is at least 44 pt', async () => {
  mockServer.current.withPlan();
  await launch();
  await openTrain();
  expect(small()).toEqual([]);
  await press('Edit training profile');
  await settle();
  expect(small()).toEqual([]);
  await press('Save');
  await settle();
  await press('Start Full body A');
  await settle();
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Complete Goblet squat set 1' }));
  await settle();
  expect(small()).toEqual([]);
});

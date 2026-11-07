// The coach chat end to end in Jest (prd/08 §4.2, M6 S9): a reply streamed event by event from
// a fake SSE server; a cut connection and a return to the foreground recovered with `?after=`;
// "Tap to retry" with the same key (and the JSON replay it can get back); the refusals before
// the stream. The real navigator, store and API client; only the server is fake.
import { AppState, type AppStateStatus } from 'react-native';
import { fireEvent, screen } from '@testing-library/react-native';

import type { SqlDb } from '@/offline/db';

import { json, problem } from '../api/fakeServer';
import { memoryDb } from '../offline/mealServer';
import { CoachServer, USER_REF, liveStream, message, sse } from './coachServer';
import { launch, openCoach, press, send, settle, teardown } from './harness';

const mockServer = { current: new CoachServer() };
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
const accepted = (used = 3) => ['message.accepted', { user_message: USER_REF, usage: { used, limit: 5, bonus: 0 } }] as [string, unknown];
const reply = (content: string, extra = {}) => ({ ...message('assistant', content, extra), created_at: '2026-11-07T10:00:05Z' });

beforeEach(() => {
  mockServer.current = new CoachServer().withPlan();
  mockDb.current = memoryDb();
});

afterEach(teardown);

describe('G1: a streamed reply', () => {
  it('shows the disclosure, the status line, the reply growing, the meter, then the history', async () => {
    server().messages = [message('user', 'Morning!'), message('assistant', 'Morning, Lina. Ready for today?')];
    await launch();
    await openCoach();
    expect(screen.getByText('An AI coach, not a doctor or a certified professional.')).toBeTruthy();
    expect(screen.getByText('Morning, Lina. Ready for today?')).toBeTruthy();
    expect(screen.getByTestId('coach-meter')).toHaveTextContent('3 of 5 messages left today');

    const stream = liveStream();
    server().onSend = () => stream.response;
    await send('How did I do this week?');
    expect(screen.getByText('How did I do this week?')).toBeTruthy();
    expect(screen.getByText('Sending…')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();

    stream.send(...accepted(3));
    await settle();
    expect(screen.getByTestId('coach-meter')).toHaveTextContent('2 of 5 messages left today');
    expect(screen.queryByText('Sending…')).toBeNull();

    stream.send('status', { text: 'Checking your log…' });
    await settle();
    expect(screen.getByText('Checking your log…')).toBeTruthy();

    stream.send('delta', { text: 'You logged 6 of 7 days. ' });
    await settle();
    expect(screen.getByText('You logged 6 of 7 days.', { exact: false })).toBeTruthy();
    expect(screen.queryByText('Checking your log…')).toBeNull();

    stream.send('delta', { text: 'Nice work.' });
    await settle();
    expect(screen.getByText('You logged 6 of 7 days. Nice work.')).toBeTruthy();

    stream.send('message.completed', { assistant_message: reply('You logged 6 of 7 days. Nice work.') });
    stream.close();
    await settle();
    expect(screen.getAllByText('You logged 6 of 7 days. Nice work.')).toHaveLength(1);
    expect(screen.getAllByText('How did I do this week?')).toHaveLength(1);
    expect(screen.queryByText('Tap to retry')).toBeNull();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled(); // the box is empty again
    // Once the reply is done the meter follows `/me` again, where a refunded unit shows.
    expect(screen.getByTestId('coach-meter')).toHaveTextContent('3 of 5 messages left today');

    const [call] = server().sends;
    expect(call).toMatchObject({ accept: 'text/event-stream', content: 'How did I do this week?' });
    expect(call!.key).toMatch(/^[0-9a-f-]{36}$/);
    expect(server().calls.filter((c) => c.path === '/v1/coach/messages' && c.method === 'GET')).toHaveLength(1); // never refetched
  });
});

describe('G2: disconnects and retries', () => {
  it('recovers a reply cut off by the network through ?after=', async () => {
    await launch();
    await openCoach();
    const stream = liveStream();
    server().onSend = () => stream.response;
    await send('Plan my dinner');
    stream.send(...accepted());
    stream.send('delta', { text: 'Try the salmon' });
    await settle();
    // The server finishes the reply while the phone is offline.
    server().messages = [{ ...message('user', 'Plan my dinner'), ...USER_REF }, reply('Try the salmon with rice.')];
    stream.cut();
    await settle();
    expect(server().historyQueries).toContain(`?after=${encodeURIComponent(USER_REF.created_at)}&limit=30`);
    expect(screen.getByText('Try the salmon with rice.')).toBeTruthy();
    expect(screen.queryByText('Tap to retry')).toBeNull();
  });

  it('looks for the reply when the app returns to the foreground mid-reply', async () => {
    // React Native's Jest preset mocks AppState; the listeners the app registered are its calls.
    expect(jest.isMockFunction(AppState.addEventListener)).toBe(true);
    jest.mocked(AppState.addEventListener).mockClear();
    await launch();
    await openCoach();
    const stream = liveStream();
    server().onSend = () => stream.response;
    await send('Plan my dinner');
    stream.send(...accepted());
    await settle();
    server().messages = [reply('Salmon tonight.')];
    const listeners = jest.mocked(AppState.addEventListener).mock.calls
      .filter(([type]) => type === 'change').map(([, l]) => l as (s: AppStateStatus) => void);
    expect(listeners.length).toBeGreaterThan(0);
    for (const l of listeners) l('active');
    await settle();
    expect(screen.getByText('Salmon tonight.')).toBeTruthy();
    stream.send('message.completed', { assistant_message: reply('Salmon tonight.') }); // the late original: ignored
    stream.close();
    await settle();
    expect(screen.getAllByText('Salmon tonight.')).toHaveLength(1);
  });

  it('keeps a reply cut off by the server with "Tap to retry", which resends the same key', async () => {
    await launch();
    await openCoach();
    server().onSend = () => sse([accepted(), ['delta', { text: 'Your protein was' }],
                                 ['error', { code: 'COACH_UNAVAILABLE', message: 'Your coach got cut off. Tap to retry.', quota_refunded: true }]]);
    await send('Protein this week?');
    expect(screen.getByText('Your protein was')).toBeTruthy();
    expect(screen.getByText('Your coach got cut off.')).toBeTruthy();

    server().onSend = () => sse([accepted(), ['delta', { text: 'Your protein was on target 5 days.' }],
                                 ['message.completed', { assistant_message: reply('Your protein was on target 5 days.') }]]);
    await press('Tap to retry');
    expect(screen.getByText('Your protein was on target 5 days.')).toBeTruthy();
    expect(screen.queryByText('Tap to retry')).toBeNull();
    const [first, second] = server().sends;
    expect(second!.key).toBe(first!.key);
    expect(second!.content).toBe('Protein this week?');
  });

  it('keeps a failed message the server saved in the list when the next one is sent', async () => {
    await launch();
    await openCoach();
    server().onSend = () => sse([accepted(), ['delta', { text: 'Your protein was' }],
                                 ['error', { code: 'COACH_UNAVAILABLE', message: 'cut off', quota_refunded: true }]]);
    await send('Protein this week?');
    server().onSend = () => sse([['message.accepted', { user_message: { id: 'u2', created_at: '2026-11-07T10:02:00Z' },
                                                         usage: { used: 3, limit: 5, bonus: 0 } }],
                                 ['message.completed', { assistant_message: { ...reply('Sure.'), created_at: '2026-11-07T10:02:01Z' } }]]);
    await send('Never mind, plan lunch');
    expect(screen.getByText('Protein this week?')).toBeTruthy();
    expect(screen.getByText('Your protein was')).toBeTruthy();
    expect(screen.getByText('This reply was cut off.')).toBeTruthy();
    expect(screen.getByText('Sure.')).toBeTruthy();
    expect(screen.queryByText('Tap to retry')).toBeNull();
  });

  it('offers "Tap to retry" on 503 COACH_UNAVAILABLE, and shows the saved reply a resend gets back as JSON', async () => {
    await launch();
    await openCoach();
    server().onSend = () => problem(503, 'COACH_UNAVAILABLE', { quota_refunded: false });
    await send('Hello?');
    expect(screen.getByText('Your coach is temporarily unavailable.')).toBeTruthy();
    expect(screen.getByText('Hello?')).toBeTruthy();

    server().onSend = () => json(200, { user_message: USER_REF, assistant_message: reply('Hi! I am here.'),
                                        usage: { used: 3, limit: 5, bonus: 0 }, actions: [], quota_refunded: false },
                                 { 'Idempotent-Replay': 'true' });
    await press('Tap to retry');
    expect(screen.getByText('Hi! I am here.')).toBeTruthy();
    expect(screen.queryByText('Tap to retry')).toBeNull();
    expect(server().sends[1]!.key).toBe(server().sends[0]!.key);
  });
});

describe('G4: refusals before the stream', () => {
  it('COACH_BUSY says the coach is still answering and keeps the text', async () => {
    await launch();
    await openCoach();
    server().onSend = () => problem(409, 'COACH_BUSY');
    await send('One more thing');
    expect(screen.getByText('Your coach is still answering your last message. Try again in a moment.')).toBeTruthy();
    expect(screen.getByLabelText('Message your coach').props.value).toBe('One more thing');
    expect(screen.queryByText('Tap to retry')).toBeNull();
  });

  it('QUOTA_EXHAUSTED opens the limit sheet with the count and the reset time, and keeps the text', async () => {
    await launch();
    await openCoach();
    server().onSend = () => problem(429, 'QUOTA_EXHAUSTED', { feature: 'coach_message', reason: 'daily_limit', used: 5, limit: 5,
                                                               bonus: 0, resets_at: '2026-11-08T00:00:00Z', options: ['upgrade'] });
    await send('Another question');
    expect(screen.getByText('No coach messages left today')).toBeTruthy();
    expect(screen.getByText("You've sent 5 of 5 coach messages today.")).toBeTruthy();
    expect(screen.getByText(/^Your messages come back /)).toBeTruthy();
    expect(screen.getByLabelText('Message your coach').props.value).toBe('Another question');
    await press('OK');
    expect(screen.queryByText('No coach messages left today')).toBeNull();
  });

  it('COACHING_PAUSED opens the safety sheet; with confirm_age an adult birth date lifts the pause', async () => {
    await launch();
    await openCoach();
    server().onSend = () => problem(403, 'COACHING_PAUSED', { resources_url: 'https://findahelpline.com', action_required: 'confirm_age' });
    await send('Hi');
    expect(screen.getByText('Coaching is paused')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Find a helpline' })).toBeTruthy();
    expect(screen.queryByText(/\bPro\b|[Uu]pgrade/)).toBeNull(); // never an upgrade surface
    await press('Confirm my age');
    await screen.findByText('Confirm your age');
    await fireEvent.changeText(screen.getByLabelText('Day'), '14');
    await fireEvent.changeText(screen.getByLabelText('Month'), '03');
    await fireEvent.changeText(screen.getByLabelText('Year'), '1994');
    await press('Confirm');
    expect(server().ageConfirmations).toEqual(['1994-03-14']);
    expect(screen.getByText('An AI coach, not a doctor or a certified professional.')).toBeTruthy(); // back on the chat
  });

  it('CONSENT_REQUIRED points to Privacy', async () => {
    await launch();
    await openCoach();
    server().onSend = () => problem(403, 'CONSENT_REQUIRED', { consent: 'health_data' });
    await send('Hi');
    expect(screen.getByText(/needs your consent to use your health data/)).toBeTruthy();
    await press('Open Privacy');
    expect(await screen.findByText('Privacy & consents')).toBeTruthy();
  });
});

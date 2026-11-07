// Chips and proposals in Jest (prd/08 §4.2, §3; M6 S9 G3): a "Saved" chip's Undo inside and
// outside its window; a "Proposed" chip opening the review, Accept applying it (the plan read
// again) and Undo taking it back; Decline; a suggestion that stopped being pending.
import { screen } from '@testing-library/react-native';

import type { SqlDb } from '@/offline/db';

import { memoryDb } from '../offline/mealServer';
import { CoachServer, USER_REF, message, proposal, sse } from './coachServer';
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
const WEIGHT = '0190f000-0000-7000-8000-0000000c0001';
const KNEE = '0190f000-0000-7000-8000-0000000c0002';
const chip = (type: string, id: string, summary: string, undoUntil: string) =>
  ({ type, id, summary, undo: { type, id }, undo_until: undoUntil });

beforeEach(() => {
  mockServer.current = new CoachServer().withPlan();
  mockDb.current = memoryDb();
});

afterEach(teardown);

describe('saved chips', () => {
  it("Undo inside the window calls POST /coach/undo and says it's undone", async () => {
    server().messages = [message('user', 'I weighed 80.5 this morning'),
                         message('assistant', 'Logged it.', { actions: [chip('weight_logged', WEIGHT, 'Logged 80.5 kg', '2099-01-01T00:00:00Z')] })];
    await launch();
    await openCoach();
    expect(screen.getByText('Logged 80.5 kg')).toBeTruthy();
    await press('Undo: Logged 80.5 kg');
    expect(server().undos).toEqual([{ type: 'weight_logged', id: WEIGHT }]);
    expect(screen.getByText('Undone')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Undo: Logged 80.5 kg' })).toBeNull();
  });

  it("shows that it can't be undone once the window has passed, on the phone or on the server", async () => {
    server().messages = [message('assistant', 'Noted.', { actions: [
      chip('injury_recorded', KNEE, 'Noted: left knee (mild)', '2026-01-01T00:00:00Z'),
      chip('weight_logged', WEIGHT, 'Logged 80.5 kg', '2099-01-01T00:00:00Z'),
    ] })];
    server().expiredUndo.add(WEIGHT); // the phone's clock thinks there's time; the server knows better
    await launch();
    await openCoach();
    expect(screen.queryByRole('button', { name: 'Undo: Noted: left knee (mild)' })).toBeNull();
    expect(screen.getAllByText("Can't be undone here any more. Change it in Settings.")).toHaveLength(1);
    await press('Undo: Logged 80.5 kg');
    expect(server().undos).toEqual([]);
    expect(screen.getAllByText("Can't be undone here any more. Change it in Settings.")).toHaveLength(2);
  });
});

describe('proposals', () => {
  const streamProposal = () => {
    const action = { type: 'plan_change_proposed', proposal_id: proposal().id, summary: proposal().summary, plan_id: proposal().plan_id };
    const assistant = { ...message('assistant', 'I suggest a swap for your knee.', { actions: [action] }), created_at: '2026-11-07T10:00:05Z' };
    server().onSend = () => sse([
      ['message.accepted', { user_message: USER_REF, usage: { used: 1, limit: 5, bonus: 0 } }],
      ['status', { text: 'Checking that change…' }],
      ['action', action],
      ['delta', { text: 'I suggest a swap for your knee.' }],
      ['message.completed', { assistant_message: assistant }],
    ]);
  };

  it('a Proposed chip opens the review; Accept applies it and refreshes the plan; Undo takes it back', async () => {
    server().proposals = [proposal()];
    streamProposal();
    await launch();
    await openCoach();
    await send('My knee hurts on squats');
    expect(screen.getByText('Proposed: Goblet squat → leg press')).toBeTruthy();

    await press('Review the suggestion: Goblet squat → leg press');
    expect(await screen.findByText("Your coach's suggestion")).toBeTruthy();
    expect(screen.getByText('Your knee is sore on deep squats.')).toBeTruthy();
    expect(screen.getByText('For your plan: Full body, 3 days')).toBeTruthy();
    expect(screen.getByTestId('proposal-status')).toHaveTextContent(/^Waiting for you · open until /);

    const planReads = () => server().calls.filter((c) => c.method === 'GET' && c.path === '/v1/plans/active').length;
    const before = planReads();
    await press('Accept');
    expect(server().decisions).toEqual([`accept:${proposal().id}`]);
    expect(screen.getByTestId('proposal-status')).toHaveTextContent('Accepted');
    expect(planReads()).toBeGreaterThan(before);

    await press('Undo this change');
    expect(server().decisions).toEqual([`accept:${proposal().id}`, `undo:${proposal().id}`]);
    expect(screen.getByTestId('proposal-status')).toHaveTextContent('Undone');
    expect(screen.queryByRole('button', { name: 'Undo this change' })).toBeNull();
  });

  it('Decline closes it', async () => {
    server().proposals = [proposal()];
    streamProposal();
    await launch();
    await openCoach();
    await send('My knee hurts on squats');
    await press('Review the suggestion: Goblet squat → leg press');
    await press('Decline');
    expect(server().decisions).toEqual([`decline:${proposal().id}`]);
    expect(screen.getByTestId('proposal-status')).toHaveTextContent('Declined');
    expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull();
  });

  it("explains PROPOSAL_NOT_PENDING when it expired after the review opened", async () => {
    server().proposals = [proposal()];
    streamProposal();
    await launch();
    await openCoach();
    await send('My knee hurts on squats');
    await press('Review the suggestion: Goblet squat → leg press');
    server().proposals[0]!.status = 'expired';
    await press('Accept');
    expect(screen.getByText("This suggestion can't be accepted any more.")).toBeTruthy();
    await settle();
    expect(screen.getByTestId('proposal-status')).toHaveTextContent('Expired'); // re-read from the server
  });
});

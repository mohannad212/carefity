// The rest of the coach in Jest (M6 S9 G5, G6): history paging, Clear chat, message feedback,
// Settings → What your coach remembers, and the swap screen; then 44 pt targets and 200 % text
// on every one of them.
import { fireEvent, screen } from '@testing-library/react-native';

import type { SqlDb } from '@/offline/db';

import { textScaling, touchTargets } from '../components/helpers';
import { memoryDb } from '../offline/mealServer';
import { CoachServer, message, proposal, sse } from './coachServer';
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
const listLength = () => (screen.getByTestId('coach-messages').props.data as unknown[]).length;

beforeEach(() => {
  mockServer.current = new CoachServer().withPlan();
  mockDb.current = memoryDb();
});

afterEach(teardown);

async function openSettings() {
  await press('Settings');
}

describe('G5: the rest of the coach', () => {
  it('pages back through the history with "Load earlier messages"', async () => {
    server().messages = Array.from({ length: 35 }, (_, i) => message(i % 2 ? 'assistant' : 'user', `Message ${i + 1}`));
    await launch();
    await openCoach();
    expect(listLength()).toBe(30);
    await press('Load earlier messages');
    expect(listLength()).toBe(35);
    expect(server().historyQueries[1]).toBe(`?before=${encodeURIComponent(server().messages[5]!.created_at)}&limit=30`);
    expect(screen.queryByRole('button', { name: 'Load earlier messages' })).toBeNull();
  });

  it("Clear chat confirms, says what's kept, and empties the list", async () => {
    server().messages = [message('user', 'Hi'), message('assistant', 'Hello!')];
    await launch();
    await openCoach();
    await press('Clear chat');
    expect(screen.getByText(/What your coach remembers, your injuries and your food exclusions stay/)).toBeTruthy();
    await press('Delete messages');
    expect(screen.getByText('Chat cleared. Your coach kept 2 memories, 1 injury and 0 food exclusions.')).toBeTruthy();
    await press('Done');
    expect(screen.getByText('Ask your coach anything')).toBeTruthy();
    expect(server().messages).toEqual([]);
  });

  it('sends feedback on a reply: helpful, and a report with a reason and a note', async () => {
    const reply = message('assistant', 'Eat more protein at breakfast.');
    server().messages = [message('user', 'Tips?'), reply];
    await launch();
    await openCoach();
    await press('Feedback');
    await press('Helpful');
    expect(screen.getByText('Thanks. This helps us make your coach better.')).toBeTruthy();
    await press('Done');

    await press('Feedback');
    await press('Report this reply');
    await fireEvent.press(screen.getByRole('radio', { name: 'Incorrect' }));
    await fireEvent.changeText(screen.getByLabelText('Anything else? (optional)'), 'I am vegan');
    await press('Send report');
    expect(server().feedback).toEqual([
      { messageId: reply.id, body: { kind: 'helpful' } },
      { messageId: reply.id, body: { kind: 'report', reason: 'incorrect', note: 'I am vegan' } },
    ]);
  });

  it('Settings → What your coach remembers lists the facts and deletes one', async () => {
    await launch();
    await openSettings();
    await press('What your coach remembers');
    expect(await screen.findByText('Trains before work')).toBeTruthy();
    expect(screen.getByText('No dairy after 8 pm')).toBeTruthy();
    await press('Delete: No dairy after 8 pm');
    expect(screen.getByText('Your coach will forget: “No dairy after 8 pm”')).toBeTruthy();
    await press(/^Delete$/);
    expect(screen.queryByText('No dairy after 8 pm')).toBeNull();
    expect(server().facts.map((f) => f.content)).toEqual(['Trains before work']);
  });

  it('the swap screen shows the Pro lock for a free account', async () => {
    await launch();
    await fireEvent.press(screen.getByText('Train'));
    await settle();
    await press('Swap an exercise');
    await fireEvent.press(screen.getByRole('radio', { name: 'Goblet squat' }));
    await fireEvent.press(screen.getByRole('radio', { name: 'It hurts' }));
    await press('Swap it');
    expect(screen.getByTestId('swap-locked')).toHaveTextContent(/Swapping exercises is part of Pro/);
    expect(server().swaps).toEqual([{ plan_exercise_id: '0190f000-0000-7000-8000-0000000000d1', reason: 'pain' }]);

  });

  it('the swap screen swaps an exercise for Pro', async () => {
    server().entitlement = { ...server().entitlement, tier: 'pro', status: 'active' };
    await launch();
    await fireEvent.press(screen.getByText('Train'));
    await settle();
    await press('Swap an exercise');
    await fireEvent.press(screen.getByRole('radio', { name: 'Goblet squat' }));
    await press('Swap it');
    expect(screen.getByText('Swapped Goblet squat for Leg press.')).toBeTruthy();
    expect(server().swaps).toEqual([{ plan_exercise_id: '0190f000-0000-7000-8000-0000000000d1', reason: 'equipment' }]);
  });
});

// As in the Settings test: tab items are sized by layout, which a style check can't see.
const small = () => touchTargets(screen).filter((t) => t.label !== undefined && !String(t.label).includes(', tab, ')
                                                       && (t.height < 44 || (t.width > 0 && t.width < 44)));
const unscalable = () => textScaling(screen).filter((x) => x.allow === false || (typeof x.max === 'number' && x.max < 2));

describe('G6: accessibility', () => {
  it('the Coach tab with chips, a failed reply and the feedback sheet; the review, memory and swap screens', async () => {
    const chip = { type: 'memory_saved', id: '0190f000-0000-7000-8000-0000000c0009', summary: 'Remembered: trains early',
                   undo: { type: 'memory_saved', id: '0190f000-0000-7000-8000-0000000c0009' }, undo_until: '2099-01-01T00:00:00Z' };
    const proposed = { type: 'plan_change_proposed', proposal_id: proposal().id, summary: proposal().summary, plan_id: proposal().plan_id };
    server().messages = [message('user', 'Hi'), message('assistant', 'Hello!', { actions: [chip, proposed] })];
    server().proposals = [proposal()];
    server().onSend = () => sse([['message.accepted', { user_message: { id: 'u1', created_at: '2026-11-07T11:00:00Z' },
                                                         usage: { used: 3, limit: 5, bonus: 0 } }],
                                 ['delta', { text: 'Partly' }],
                                 ['error', { code: 'COACH_UNAVAILABLE', message: 'cut off', quota_refunded: true }]]);
    await launch();
    await openCoach();
    await send('And dinner?');
    expect(screen.getByRole('button', { name: 'Tap to retry' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Undo: Remembered: trains early' })).toBeTruthy();
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);

    await press('Feedback');
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
    await press('Report this reply');
    expect(small()).toEqual([]);
    await press('Close');

    await press('Review the suggestion: Goblet squat → leg press');
    await screen.findByText("Your coach's suggestion");
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
    await press('Close');

    await fireEvent.press(screen.getByText('Today'));
    await settle();
    await press('Settings');
    await press('What your coach remembers');
    await screen.findByText('Trains before work');
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
  });

  it('the swap screen', async () => {
    await launch();
    await fireEvent.press(screen.getByText('Train'));
    await settle();
    await press('Swap an exercise');
    expect(small()).toEqual([]);
    expect(unscalable()).toEqual([]);
  });
});

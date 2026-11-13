// Comparing check-ins (prd/07 §4.7; M7 S7 G5): the server's alignment applied, free = first vs
// latest only (any other pair opens the Pro sheet without calling the server), Pro = any two plus
// the overlay slider and the timeline, and neutral "Week N" labels only (B9).
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react-native';

import en from '@/i18n/en.json';
import { CompareScreen } from '@/features/progress/compare/CompareScreen';
import { allowed, placement, weekOf } from '@/features/progress/compare/service';
import { ThemeProvider } from '@/theme';

const photo = (id: string, view: string) => ({
  id: `${id}-${view}`, view, url: `https://api.test/v1/media/${id}-${view}`, thumb_url: `https://api.test/t/${id}-${view}`,
  width: 1200, height: 1600, face_redacted: true, landmarks: null, created_at: '',
});
const checkin = (id: string, n: number, date: string) => ({
  id, sequence_no: n, local_date: date, taken_at: `${date}T08:00:00Z`, status: 'complete', missing_views: [],
  photos: { front: photo(id, 'front'), side: photo(id, 'side'), back: photo(id, 'back') },
});
const C = [checkin('c1', 1, '2026-09-01'), checkin('c2', 2, '2026-09-29'), checkin('c3', 3, '2026-10-27')];

const mock = { tier: 'free', checkins: C as unknown[], compared: [] as string[] };
jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { entitlement: { tier: mock.tier } } }),
}));
jest.mock('@/features/progress/compare/service', () => {
  const actual = jest.requireActual('@/features/progress/compare/service');
  return {
    ...actual,
    completeCheckins: async () => mock.checkins,
    compare: async (from: string, to: string) => {
      mock.compared.push(`${from}>${to}`);
      const all = mock.checkins as { id: string }[];
      const crop = { box: [0.1, 0.05, 0.9, 0.95], padded: false };
      return { from: all.find((c) => c.id === from), to: all.find((c) => c.id === to),
        alignment: { front: { aspect: 0.75, from: crop, to: crop }, side: null, back: null } };
    },
  };
});

const nav = { goBack: jest.fn(), navigate: jest.fn() };
async function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  await render(
    <QueryClientProvider client={client}>
      <ThemeProvider><CompareScreen navigation={nav as never} route={{ key: 'c', name: 'CheckinCompare' } as never} /></ThemeProvider>
    </QueryClientProvider>,
  );
}
const pick = async (group: string, label: string) => {
  await act(async () => fireEvent.press(within(screen.getByLabelText(group)).getByLabelText(label)));
};

beforeEach(() => {
  mock.tier = 'free';
  mock.checkins = C;
  mock.compared = [];
});

describe('G5: the rules', () => {
  it('free may compare only the first with the latest; Pro any two', () => {
    expect(allowed(false, C as never, 'c1', 'c3')).toBe(true);
    expect(allowed(false, C as never, 'c3', 'c1')).toBe(true);
    expect(allowed(false, C as never, 'c1', 'c2')).toBe(false);
    expect(allowed(true, C as never, 'c1', 'c2')).toBe(true);
    expect(allowed(true, C as never, 'c2', 'c2')).toBe(false);
  });

  it('counts whole weeks from the first check-in', () => {
    expect(weekOf(C[0] as never, C[0] as never)).toBe(0);
    expect(weekOf(C[0] as never, C[2] as never)).toBe(8);
  });

  it('places a photo so its crop box fills the frame (a box past an edge leaves a margin)', () => {
    expect(placement([0.25, 0, 0.75, 1], { width: 1000, height: 2000 }, 100))
      .toEqual({ width: 200, height: 400, left: -50, top: -0 });
    const padded = placement([-0.1, 0, 0.9, 1], { width: 1000, height: 1000 }, 100);
    expect(padded.left).toBeCloseTo(10, 6); // the photo starts 10 px in: the margin is filled
  });
});

describe('G5: the screen', () => {
  it('free: first vs latest by default, aligned, with neutral labels', async () => {
    await show();
    expect(await screen.findByText('Week 0 → Week 8')).toBeTruthy();
    expect(mock.compared).toEqual(['c1>c3']);
    expect(screen.getByLabelText('Week 0, Front photo')).toBeTruthy();
    expect(screen.getByLabelText('Week 8, Front photo')).toBeTruthy();
  });

  it('free: another pair or a Pro mode opens the Pro sheet and asks the server nothing', async () => {
    await show();
    await screen.findByText('Week 0 → Week 8');
    await pick('To', 'Week 4');
    expect(screen.getByText('Comparing any check-ins is part of Pro')).toBeTruthy();
    await act(async () => fireEvent.press(screen.getAllByLabelText('Done').slice(-1)[0]!));
    await pick('Comparison', 'Slider');
    expect(screen.getByText('Comparing any check-ins is part of Pro')).toBeTruthy();
    expect(mock.compared).toEqual(['c1>c3']);
  });

  it('Pro: any pair, the overlay slider and the timeline', async () => {
    mock.tier = 'pro';
    await show();
    await screen.findByText('Week 0 → Week 8');
    await pick('To', 'Week 4');
    expect(await screen.findByText('Week 0 → Week 4')).toBeTruthy();
    expect(mock.compared).toEqual(['c1>c3', 'c1>c2']);
    await pick('Comparison', 'Slider');
    expect(screen.getAllByLabelText(/Reveal/).length).toBeGreaterThan(0);
    await pick('Comparison', 'Timeline');
    expect(screen.getAllByLabelText(/^Week \d+, Front photo$/)).toHaveLength(3);
  });

  it('with fewer than two check-ins it explains instead', async () => {
    mock.checkins = [C[0]];
    await show();
    expect(await screen.findByText(/Comparing needs two check-ins/)).toBeTruthy();
  });

  it('B9: no body words, scores or judgements in the comparison text', () => {
    const text = Object.values(en.compare).join(' ').toLowerCase(); // what users read, not the keys
    for (const word of ['fat', 'thin', 'slim', 'ideal', 'score', 'better', 'worse', 'body']) {
      expect(text).not.toContain(word);
    }
  });
});

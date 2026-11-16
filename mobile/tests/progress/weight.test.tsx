// Weight on Progress (prd/07 §3; M7 S7 G1-G2): the dots and the trend from trend.ts, the weekly
// rate, the 3% note, and adding a weight with the measuring guidance shown the first time.
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { WeightCard } from '@/features/progress/weight/WeightCard';
import { project } from '@/features/progress/weight/WeightChart';
import { type WeightEntry, saveWeight, summarise } from '@/features/progress/weight/service';
import { trendSeries } from '@/features/progress/trend';
import { ThemeProvider } from '@/theme';

const mockStore = new Map<string, string>();
jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true,
  default: {
    getItem: async (k: string) => mockStore.get(k) ?? null,
    setItem: async (k: string, v: string) => void mockStore.set(k, v),
  },
}));
const mockServer = { entries: [] as WeightEntry[], saved: [] as number[], system: 'metric' };
jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { user: { unit_system: mockServer.system } } }),
}));
jest.mock('@/features/progress/weight/service', () => {
  const actual = jest.requireActual('@/features/progress/weight/service');
  return {
    ...actual,
    fetchWeights: async () => mockServer.entries,
    saveWeight: async (kg: number) => {
      mockServer.saved.push(kg);
      mockServer.entries = [...mockServer.entries, mockEntry('2026-11-13', kg)];
    },
  };
});

const TODAY = new Date(2026, 10, 13);
function mockEntry(day: string, kg: number): WeightEntry {
  return { id: day, local_date: day, weight_kg: kg, measured_at: `${day}T07:00:00Z`, source: 'manual', external_id: null, updated_at: '' };
}
const entry = mockEntry;
const series = (start: number, days: number, kg: (i: number) => number) =>
  Array.from({ length: days }, (_, i) => entry(`2026-11-${String(start + i).padStart(2, '0')}`, kg(i)));

async function show() {
  await render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })}>
      <ThemeProvider>
        <WeightCard />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockStore.clear();
  mockServer.entries = [];
  mockServer.saved = [];
  mockServer.system = 'metric';
});

describe('G1: the chart and its numbers', () => {
  it('draws the trend that trend.ts computes, and one dot per weigh-in day', () => {
    const entries = [...series(1, 10, (i) => 80 - i * 0.1), entry('2026-11-10', 79.3)];
    const s = summarise(entries, TODAY);
    expect(s.trend).toEqual(trendSeries(entries.map((e) => [e.local_date, e.weight_kg] as const)));
    expect(s.dots).toHaveLength(10); // two entries on the 10th are one dot (their mean)
    expect(s.dots[9]![1]).toBeCloseTo((79.1 + 79.3) / 2, 6);
    const shape = project(s.dots, s.trend, 300);
    expect(shape.dots).toHaveLength(10);
    expect(shape.line.startsWith('M')).toBe(true);
    expect(shape.line.split('L')).toHaveLength(10);
  });

  it('has no weekly rate under a week of data, and a rate after', () => {
    expect(summarise(series(1, 5, () => 80), TODAY).rate).toBeNull();
    expect(summarise(series(1, 10, (i) => 80 - i * 0.1), TODAY).rate).toBeCloseTo(-0.7, 6);
  });

  it('notes daily changes when the latest weigh-in is more than 3% off the trend', () => {
    expect(summarise([...series(1, 10, () => 80), entry('2026-11-12', 83)], TODAY).note).toBe(true);
    expect(summarise([...series(1, 10, () => 80), entry('2026-11-12', 81)], TODAY).note).toBe(false);
  });

  it('shows the rate and the note on the card, and an empty state with no weigh-ins', async () => {
    await show();
    expect(await screen.findByText(/No weigh-ins yet/)).toBeTruthy();
    mockServer.entries = series(1, 10, (i) => 80 - i * 0.1);
    await show();
    expect(await screen.findByText('Trend: −0.7 kg/week')).toBeTruthy();
    expect(screen.getByLabelText(/Weight chart/)).toBeTruthy();
    expect(screen.queryByText(/the trend is what counts/)).toBeNull();
    mockServer.entries = [...series(1, 10, () => 80), entry('2026-11-12', 83)];
    await show();
    expect(await screen.findByText(/the trend is what counts/)).toBeTruthy();
  });
});

describe('G2: adding a weight', () => {
  it('shows the guidance the first time, then behind a button, and saves in kg', async () => {
    mockServer.system = 'imperial';
    await show();
    await act(async () => fireEvent.press(await screen.findByLabelText('Add weight')));
    expect(screen.getByText(/ideally in the morning/)).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText('Weight (lb)'), '176.4');
    await act(async () => fireEvent.press(screen.getByLabelText('Save')));
    expect(mockServer.saved[0]).toBeCloseTo(80.01, 1);
    expect(await screen.findByLabelText('Latest: 176.4 lb')).toBeTruthy(); // the chart refreshed

    await act(async () => fireEvent.press(screen.getByLabelText('Add weight')));
    expect(screen.queryByText(/ideally in the morning/)).toBeNull();
    await act(async () => fireEvent.press(screen.getByLabelText('How to weigh yourself')));
    expect(screen.getByText(/ideally in the morning/)).toBeTruthy();
  });

  it('refuses a weight outside 25-350 kg before sending anything', async () => {
    await show();
    await act(async () => fireEvent.press(await screen.findByLabelText('Add weight')));
    await fireEvent.changeText(screen.getByLabelText('Weight (kg)'), '12');
    await act(async () => fireEvent.press(screen.getByLabelText('Save')));
    expect(screen.getByText('Enter a weight between 25 and 350 kg.')).toBeTruthy();
    expect(mockServer.saved).toEqual([]);
    const real = jest.requireActual('@/features/progress/weight/service') as { saveWeight: typeof saveWeight };
    expect(() => real.saveWeight(400)).toThrow(RangeError); // the service refuses it too
  });
});

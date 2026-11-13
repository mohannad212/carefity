// The Progress tab (prd/07 §4, §7): the latest check-in's photos and date, when the next is due
// (every 4 weeks), and what the photos are for: the user's own record, never the AI coach (D16).
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react-native';

import { ProgressScreen } from '@/features/progress/ProgressScreen';
import { nextDue } from '@/features/progress/checkin/service';
import { ThemeProvider } from '@/theme';

const mockLatest: { current: unknown } = { current: null };
jest.mock('@/features/progress/checkin/service', () => ({
  ...jest.requireActual('@/features/progress/checkin/service'),
  latestCheckin: async () => mockLatest.current,
}));

// The weight and InBody cards on the same screen: no data, no navigation container.
jest.mock('@/features/progress/weight/service', () => ({
  ...jest.requireActual('@/features/progress/weight/service'),
  fetchWeights: async () => [],
}));
jest.mock('@/features/progress/inbody/service', () => ({
  ...jest.requireActual('@/features/progress/inbody/service'),
  listConfirmed: async () => [],
}));
jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { user: { unit_system: 'metric' } } }),
}));
jest.mock('@react-navigation/native', () => ({
  ...jest.requireActual('@react-navigation/native'),
  useNavigation: () => ({ navigate: jest.fn() }),
}));
jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true, default: { getItem: async () => null, setItem: async () => undefined },
}));

const thumb = (view: string) => ({ view, thumb_url: `https://api.test/v1/media/${view}` });

async function show() {
  const nav = { navigate: jest.fn(), addListener: () => () => undefined } as never;
  await render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })}>
      <ThemeProvider>
        <ProgressScreen navigation={nav} route={{ key: 'p', name: 'Progress' } as never} />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

test('the next check-in is due 4 weeks after the last, across month and year ends', () => {
  expect(nextDue('2026-11-12')).toBe('2026-12-10');
  expect(nextDue('2026-12-20')).toBe('2027-01-17');
});

test('with no check-in yet: what they are for, and a way to start', async () => {
  mockLatest.current = null;
  await show();
  expect(await screen.findByText('What check-ins are for')).toBeTruthy();
  expect(screen.getByText(/never go to the AI coach/)).toBeTruthy();
  expect(screen.getByLabelText('New check-in')).toBeTruthy();
  expect(screen.queryByText(/Last check-in/)).toBeNull();
});

test('the latest check-in shows its three photos and when the next is due', async () => {
  mockLatest.current = {
    id: 'c1', status: 'complete', local_date: '2026-11-12',
    photos: { front: thumb('front'), side: thumb('side'), back: thumb('back') },
  };
  await show();
  expect(await screen.findByText(/Last check-in/)).toBeTruthy();
  expect(screen.getAllByLabelText(/^(Front|Side|Back)$/)).toHaveLength(3);
  expect(screen.getByText(/Next check-in: .*(every 4 weeks)/)).toBeTruthy();
});

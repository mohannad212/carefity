// Deleting and withdrawing (prd/07 §4.8, PR-7 app half; M7 S7 G6): a check-in is deleted only
// after a confirmation; Privacy's "Store my check-in photos" switch asks before deleting every
// photo (CONFIRMATION_REQUIRED → confirm → confirm_delete), then the check-ins are refetched.
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { ProgressScreen } from '@/features/progress/ProgressScreen';
import { PrivacyScreen } from '@/features/settings/PrivacyScreen';
import { ThemeProvider } from '@/theme';

const mock = { calls: [] as string[], granted: true, latest: null as unknown, needsConfirm: true };

jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { user: { ai_food_fallback: true, unit_system: 'metric' }, consents: {}, entitlement: { tier: 'free' }, usage: [] } }),
  useConfig: () => ({ data: { legal: { body_photos_store: 'photos-2026-11', images_train: 'img-1', privacy: 'p-1' } } }),
  useConsents: () => ({ data: { body_photos_store: { granted: mock.granted, document_version: 'photos-2026-11' } } }),
}));
jest.mock('@/features/settings/service', () => {
  const actual = jest.requireActual('@/features/settings/service');
  return {
    ...actual,
    setConsent: async (_q: unknown, purpose: string, granted: boolean, version: string, confirmDelete = false) => {
      if (!granted && !confirmDelete && mock.needsConfirm) throw new actual.NeedsConfirmation('confirm');
      mock.calls.push(`consent ${purpose} ${granted} ${version} confirm=${confirmDelete}`);
      mock.granted = granted;
    },
  };
});
jest.mock('@/features/progress/checkin/service', () => ({
  ...jest.requireActual('@/features/progress/checkin/service'),
  latestCheckin: async () => mock.latest,
  deleteCheckin: async (id: string) => {
    mock.calls.push(`delete ${id}`);
    mock.latest = null;
  },
}));
jest.mock('@/features/progress/weight/service', () => ({
  ...jest.requireActual('@/features/progress/weight/service'),
  fetchWeights: async () => [],
}));
jest.mock('@/features/progress/inbody/service', () => ({
  ...jest.requireActual('@/features/progress/inbody/service'),
  listConfirmed: async () => [],
}));
jest.mock('@react-navigation/native', () => ({
  ...jest.requireActual('@react-navigation/native'),
  useNavigation: () => ({ navigate: jest.fn() }),
}));
jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true, default: { getItem: async () => null, setItem: async () => undefined },
}));

const thumb = (view: string) => ({ view, thumb_url: `https://api.test/t/${view}` });
const nav = { navigate: jest.fn(), addListener: () => () => undefined, goBack: jest.fn() };
async function show(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  await render(<QueryClientProvider client={client}><ThemeProvider>{ui}</ThemeProvider></QueryClientProvider>);
}
const press = async (label: string) => {
  await act(async () => fireEvent.press(screen.getByLabelText(label)));
};

beforeEach(() => {
  mock.calls = [];
  mock.granted = true;
  mock.needsConfirm = true;
  mock.latest = { id: 'c1', status: 'complete', local_date: '2026-11-12', photos: { front: thumb('front'), side: thumb('side'), back: thumb('back') } };
});

test('a check-in is deleted only after confirming, and Progress then shows none', async () => {
  await show(<ProgressScreen navigation={nav as never} route={{ key: 'p', name: 'Progress' } as never} />);
  expect(await screen.findByText(/Last check-in/)).toBeTruthy();
  await press('Delete this check-in');
  expect(screen.getByText('Delete this check-in?')).toBeTruthy();
  await press('Keep it');
  expect(mock.calls).toEqual([]);
  await press('Delete this check-in');
  await press('Delete check-in');
  expect(mock.calls).toEqual(['delete c1']);
  expect(screen.queryByText(/Last check-in/)).toBeNull();
});

test('switching off check-in photos asks first, then withdraws with confirm_delete', async () => {
  await show(<PrivacyScreen navigation={nav as never} route={{ key: 'pr', name: 'Privacy' } as never} />);
  await press('Store my check-in photos');
  expect(screen.getByText('Delete all your check-in photos?')).toBeTruthy();
  expect(screen.getByText(/Your check-in dates stay/)).toBeTruthy();
  await press('Keep it on');
  expect(mock.calls).toEqual([]); // nothing withdrawn
  await press('Store my check-in photos');
  await press('Turn off and delete');
  expect(mock.calls).toEqual(['consent body_photos_store false photos-2026-11 confirm=true']);
});

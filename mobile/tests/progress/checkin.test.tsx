// The check-in flow (prd/07 §4.1–§4.2, B5 amended 2026-11-13): consent, then front, side and
// back from the camera or the library, with the server's verdict. A photo that fails any check
// isn't stored: every fix is listed, then Retake or Choose another.
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { CheckinScreen } from '@/features/progress/checkin/CheckinScreen';
import { captureMeta } from '@/features/progress/checkin/service';
import { ThemeProvider } from '@/theme';

const mockState = { granted: true as boolean | undefined };
const mockCalls: string[] = [];
const mockUploads: Array<unknown> = [];

jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { consents: {} } }),
  useConfig: () => ({ data: { legal: { body_photos_store: 'photos-2026-11' } } }),
  useConsents: () => ({ data: { body_photos_store: { granted: mockState.granted } } }),
}));
jest.mock('@/features/settings/service', () => ({
  setConsent: async (_q: unknown, purpose: string, granted: boolean, version: string) => {
    mockCalls.push(`consent ${purpose} ${granted} ${version}`);
    mockState.granted = granted;
  },
}));
jest.mock('@/features/progress/checkin/service', () => {
  const actual = jest.requireActual('@/features/progress/checkin/service');
  return {
    ...actual,
    pickPhoto: async (source: string) => ({ uri: `file:///p/${mockCalls.length}.jpg`, source }),
    createCheckin: async () => {
      mockCalls.push('create');
      return { id: 'c1', photos: {} };
    },
    uploadPhoto: async (id: string, view: string, picked: { source: string }) => {
      mockCalls.push(`upload ${id} ${view} ${picked.source}`);
      return mockUploads.shift();
    },
    completeCheckin: async (id: string) => {
      mockCalls.push(`complete ${id}`);
      return { id };
    },
  };
});

const ok = { ok: true, checkin: { id: 'c1', photos: {} } };
const rejected = (reason: string, ...checks: string[]) => ({ ok: false, rejection: { reason, checks } });
const goBack = jest.fn();

async function show() {
  const client = new QueryClient();
  const nav = { goBack } as never;
  return await render(
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <CheckinScreen navigation={nav} route={{ key: 'k', name: 'Checkin' } as never} />
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

async function press(label: string) {
  await act(async () => {
    fireEvent.press(screen.getByLabelText(label));
  });
}

beforeEach(() => {
  mockState.granted = true;
  mockCalls.length = 0;
  mockUploads.length = 0;
  goBack.mockReset();
});

test('the consent screen comes first, with the current document version', async () => {
  mockState.granted = undefined;
  await show();
  expect(screen.getByText('Your check-in photos')).toBeTruthy();
  await press('I agree');
  expect(mockCalls).toEqual(['consent body_photos_store true photos-2026-11']);
});

test('front, side and back, with a rejected photo fixed by a retake', async () => {
  mockUploads.push(ok, rejected('pose_invalid', 'step_closer', 'arms_away', 'backlit'), ok, ok);
  await show();
  expect(screen.getByText('Front photo')).toBeTruthy();
  await press('Take photo');
  expect(screen.getByText('Side photo')).toBeTruthy(); // a passing photo moves straight on

  await press('Choose from library');
  expect(screen.getByText(/can't be used yet/)).toBeTruthy();
  for (const fix of ['Stand a little closer to the camera', 'Arms slightly away from your sides',
    'Avoid standing in front of a window']) {
    expect(screen.getByText(`•  ${fix}`)).toBeTruthy(); // every fix, not just the first
  }
  expect(screen.queryByLabelText(/Keep/)).toBeNull(); // a failed photo can't be kept
  await press('Retake photo');
  expect(screen.getByText('Back photo')).toBeTruthy();

  await press('Take photo');
  expect(screen.getByText('Check-in saved')).toBeTruthy();
  expect(mockCalls).toEqual([
    'create',
    'upload c1 front camera',
    'upload c1 side library',
    'upload c1 side camera',
    'upload c1 back camera',
    'complete c1',
  ]);
  await press('Done');
  expect(goBack).toHaveBeenCalled();
});

test('after a rejection the tips can be read again, or another photo chosen', async () => {
  mockUploads.push(rejected('no_person', 'one_person'), rejected('too_dark', 'light'), ok);
  await show();
  await press('Take photo');
  expect(screen.getByText('•  Make sure exactly one person, you, is in the photo')).toBeTruthy();
  await press('See the tips again');
  expect(screen.getByText('Front photo')).toBeTruthy();
  await press('Take photo');
  expect(screen.getByText(/too dark or too bright/)).toBeTruthy();
  await press('Choose another from library');
  expect(screen.getByText('Side photo')).toBeTruthy();
});

test('the photo carries its source and no tilt', () => {
  expect(JSON.parse(captureMeta('library'))).toEqual({ source: 'library' });
});

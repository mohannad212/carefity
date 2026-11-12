// The check-in flow (prd/07 §4.1–§4.2, B5 amended 2026-11-13): consent, then front, side and
// back from the camera or the library, with the server's verdict. A rejection asks for another
// photo; a photo kept with advice shows its first warning with Retake or Keep.
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { CheckinScreen } from '@/features/progress/checkin/CheckinScreen';
import { captureMeta, firstWarning } from '@/features/progress/checkin/service';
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

const photo = (view: string, warnings: string[] = []) => ({
  ok: true, checkin: { id: 'c1', photos: {} }, photo: { view, warnings: warnings.map((check) => ({ check })) },
});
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

test('front, side and back: clean, kept with advice, rejected then replaced', async () => {
  mockUploads.push(
    photo('front'),
    photo('side', ['arms_away', 'light']),
    { ok: false, rejection: { reason: 'multiple_people', check: 'one_person' } },
    photo('back'),
  );
  await show();
  expect(screen.getByText('Front photo')).toBeTruthy();
  await press('Take photo');
  expect(screen.getByText('Side photo')).toBeTruthy(); // a clean front moves straight on

  await press('Choose from library');
  expect(screen.getByText('Arms slightly away from your sides')).toBeTruthy(); // the first warning
  await press('Keep this photo');
  expect(screen.getByText('Back photo')).toBeTruthy();

  await press('Take photo');
  expect(screen.getByText(/only you are in the photo/)).toBeTruthy();
  await press('Choose another photo');
  await press('Take photo');

  expect(screen.getByText('Check-in saved')).toBeTruthy();
  expect(mockCalls).toEqual([
    'create',
    'upload c1 front camera',
    'upload c1 side library',
    'upload c1 back camera',
    'upload c1 back camera',
    'complete c1',
  ]);
  await press('Done');
  expect(goBack).toHaveBeenCalled();
});

test('a warned photo can be retaken', async () => {
  mockUploads.push(photo('front', ['whole_body']), photo('front'));
  await show();
  await press('Take photo');
  expect(screen.getByText('Your whole body should be in the photo, head to feet')).toBeTruthy();
  await press('Retake');
  expect(screen.getByText('Front photo')).toBeTruthy();
  await press('Take photo');
  expect(screen.getByText('Side photo')).toBeTruthy();
});

test('the photo carries its source and no tilt; the first warning is the one shown', () => {
  expect(JSON.parse(captureMeta('library'))).toEqual({ source: 'library' });
  expect(firstWarning({ warnings: [{ check: 'light' }, { check: 'backlit' }] } as never)).toBe('light');
  expect(firstWarning({ warnings: [] } as never)).toBeNull();
});

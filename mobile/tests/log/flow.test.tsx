// The core loop end to end in Jest (prd/08 §4.1, M4 S6): the real navigator, tabs, Log sheet,
// camera screen, review, outbox, photo queue and Today, against a fake server on a real SQLite
// engine. Only the camera hardware and the image file handling are stubbed.
import '@/i18n';

import React from 'react';
import { NavigationContainer } from '@react-navigation/native';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import { useAuth } from '@/features/auth/store';
import { useLog } from '@/features/log/store';
import { RootNavigator } from '@/navigation/RootNavigator';
import { currentOffline, startOffline, stopOffline } from '@/offline';
import type { SqlDb } from '@/offline/db';
import { ThemeProvider } from '@/theme';

import { touchTargets } from '../components/helpers';
import { memoryDb } from '../offline/mealServer';
import { CHICKEN, LogServer, recognitionFor } from './logServer';

const mockServer = { current: new LogServer() };
const mockDb: { current: Promise<SqlDb> | null } = { current: null };
const mockShots = { count: 0 };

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
// The multipart body needs a real file; the fake server only needs the request.
jest.mock('@/api/recognitions', () => ({
  recognisePhoto: () => jest.requireMock('@/api/client').api.request('POST', '/v1/recognitions', { body: {} }),
  deletePhotoFile: () => undefined,
}));
jest.mock('@/features/log/photoFile', () => ({
  preparePhoto: async (_uri: string, _w: number, _h: number, id: string) => ({ uri: `file:///doc/${id}.jpg`, width: 1600, height: 1200 }),
}));
jest.mock('expo-camera', () => {
  const R = jest.requireActual('react');
  const CameraView = R.forwardRef((_props: unknown, ref: unknown) => {
    R.useImperativeHandle(ref, () => ({
      takePictureAsync: async () => {
        mockShots.count += 1;
        return { uri: 'file:///cache/shot.jpg', width: 4032, height: 3024 };
      },
    }));
    return null;
  });
  return { CameraView, useCameraPermissions: () => [{ granted: true, canAskAgain: true }, async () => undefined] };
});

let queryClient: QueryClient;
let taps = 0;

const press = async (name: string) => {
  taps += 1;
  await fireEvent.press(await screen.findByRole('button', { name }));
};
const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await new Promise((r) => setTimeout(r, 0)); });
/** Let the debounced preview (250 ms) fire and answer. */
const afterDebounce = () => act(async () => { await new Promise((r) => setTimeout(r, 300)); });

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

beforeEach(() => {
  mockServer.current = new LogServer();
  mockDb.current = memoryDb();
  mockShots.count = 0;
  taps = 0;
  useLog.setState({ drafts: {}, sheetOpen: false });
});

afterEach(async () => {
  await stopOffline();
  queryClient.clear();
});

it('logs a meal by photo in three taps after + Log: Photo, shutter, Save', async () => {
  await launch();
  expect(await screen.findByText('Nothing logged yet today')).toBeTruthy();
  expect(screen.getByRole('progressbar', { name: '2,000 kilocalories left of 2,000' })).toBeTruthy();

  await fireEvent.press(screen.getByRole('button', { name: 'Log food' })); // opens the sheet
  await press('Photo'); // 1
  await press('Take photo'); // 2
  await settle();
  expect(await screen.findByText('Chicken breast, grilled')).toBeTruthy();
  await afterDebounce();
  expect(screen.getAllByText('330 kcal')).toHaveLength(2); // the item and the total
  expect(screen.getByText('4 AI scans left today')).toBeTruthy();
  await press('Save'); // 3
  await settle();

  expect(taps).toBe(3);
  expect(mockShots.count).toBe(1);
  expect(mockServer.current.puts).toHaveLength(1);
  const put = mockServer.current.puts[0]!;
  expect(put.body).toMatchObject({
    source: 'photo', meal_type: expect.any(String), timezone: expect.any(String),
    items: [{ food_id: CHICKEN.id, quantity_g: 200, cooking_method: 'grilled', recognition_id: 'rec-1',
              chosen_label: 'food101/grilled_chicken', display_name: CHICKEN.name, position: 0 }],
  });
  expect(put.key).toMatch(/^[0-9a-f-]{36}$/);

  // Back on Today: the ring moved with the day summary the PUT returned.
  expect(await screen.findByRole('progressbar', { name: '1,670 kilocalories left of 2,000' })).toBeTruthy();
  expect(screen.getByText('Chicken breast, grilled')).toBeTruthy();
  expect(screen.queryByText('Not synced yet')).toBeNull();
  // The photo is not kept once the meal is saved.
  expect(await (await currentOffline()).photos.list()).toEqual([]);
});

it('an uncertain item needs one tap to confirm; another candidate or search can replace it', async () => {
  mockServer.current.recognition = recognitionFor(CHICKEN, { needsConfirmation: true });
  await launch();
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Photo');
  await press('Take photo');
  await settle();
  expect(await screen.findByText('Is this Chicken breast, grilled?')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Save' }).props.accessibilityState.disabled).toBe(true);
  expect(screen.getByText('Choose the food for each item to save.')).toBeTruthy();

  await fireEvent.press(screen.getByRole('radio', { name: 'Chicken wings, 6 percent match' }));
  await settle();
  expect(screen.getByRole('button', { name: 'Save' }).props.accessibilityState.disabled).toBe(false);
  // Chicken wings has a single cooking method, so no picker is offered.
  expect(screen.queryByRole('radiogroup', { name: 'How was it cooked?' })).toBeNull();
  await press('Save');
  await settle();
  expect(mockServer.current.puts[0]?.body.items[0]).toMatchObject({ chosen_label: 'food101/chicken_wings', cooking_method: 'none' });
});

it('offline: the photo waits, is recognised when the phone is back online, then confirmed from Today', async () => {
  await launch();
  mockServer.current.online = false;
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Photo');
  await press('Take photo');
  await settle();
  expect(await screen.findByText('Saved on this phone')).toBeTruthy();
  await press('Done');
  await settle();
  expect(await screen.findByText(/A photo is waiting for a connection/)).toBeTruthy();

  mockServer.current.online = true;
  await act(async () => { await (await currentOffline()).engine.syncNow(); });
  await settle();
  expect(await screen.findByText('Your meal photo is ready to confirm.')).toBeTruthy();
  await press('Review');
  await settle();
  await press('Save');
  await settle();
  expect(mockServer.current.puts).toHaveLength(1);
  await waitFor(() => expect(screen.queryByText('Your meal photo is ready to confirm.')).toBeNull());
});

it('a meal saved offline shows on Today at once, marked not synced, and syncs once with no duplicate', async () => {
  mockServer.current.unreachable = (method, path) => method === 'PUT' && path.startsWith('/v1/meals/');
  await launch();
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Photo');
  await press('Take photo');
  await settle();
  await afterDebounce();
  await press('Save');
  await settle();
  expect(await screen.findByText('Not synced yet')).toBeTruthy();
  // The optimistic insert moves the ring before the server has the meal.
  expect(screen.getByRole('progressbar', { name: '1,670 kilocalories left of 2,000' })).toBeTruthy();
  expect(mockServer.current.puts).toHaveLength(0);

  mockServer.current.unreachable = () => false;
  await act(async () => {
    const { outbox, engine } = await currentOffline();
    await outbox.wake();
    await engine.syncNow();
  });
  await settle();
  await waitFor(() => expect(screen.queryByText('Not synced yet')).toBeNull());
  expect(mockServer.current.puts).toHaveLength(1);
  expect(mockServer.current.meals.size).toBe(1);
  expect(screen.getByRole('progressbar', { name: '1,670 kilocalories left of 2,000' })).toBeTruthy();
});

it('logs from search: pick a food, adjust the amount, save', async () => {
  await launch();
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Search');
  await fireEvent.changeText(screen.getByLabelText('Food name'), 'rice');
  await afterDebounce();
  await settle();
  await press('White rice, cooked, 130 kcal per 100 g');
  await settle();
  await press('More Portion');
  await press('Save');
  await settle();
  expect(mockServer.current.puts[0]?.body).toMatchObject({ source: 'search', items: [{ quantity_g: 105, cooking_method: 'none' }] });
  expect(mockServer.current.puts[0]?.body.items[0]).not.toHaveProperty('recognition_id');
});

// A style check can't see sizes set by layout: the library's tab items fill the 49 pt tab bar
// by flex, and chips are as wide as their label plus 16 pt padding each side. Heights it sees.
const small = () => touchTargets(screen).filter((t) => !String(t.label).includes(', tab, ') && (t.height < 44 || (t.width > 0 && t.width < 44)));

it('every control on Today and the review is at least 44 pt', async () => {
  await launch();
  expect(small()).toEqual([]);
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Photo');
  await press('Take photo');
  await settle();
  await screen.findByText('Chicken breast, grilled');
  expect(small()).toEqual([]);
});


// The rest of logging end to end in Jest (prd/08 §3, M4 S6 part 2, E2E-9): barcode, the meal
// editor (edit and delete, online and offline) and day history, on the real navigator, outbox
// and Today, against a fake server on a real SQLite engine. The camera is stubbed; the barcode
// path is driven through the typed-number field, which runs the same lookup as a scan.
import '@/i18n';

import React from 'react';
import { NavigationContainer } from '@react-navigation/native';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { useAuth } from '@/features/auth/store';
import { useLog } from '@/features/log/store';
import { RootNavigator } from '@/navigation/RootNavigator';
import { currentOffline, startOffline, stopOffline } from '@/offline';
import type { SqlDb } from '@/offline/db';
import { ThemeProvider } from '@/theme';

import { textScaling, touchTargets } from '../components/helpers';
import { memoryDb } from '../offline/mealServer';
import { LogServer, RICE } from './logServer';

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

const press = async (name: string | RegExp) => {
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
  useLog.setState({ drafts: {}, sheetOpen: false });
});

afterEach(async () => {
  await stopOffline();
  queryClient.clear();
});


async function logChickenByPhoto() {
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Photo');
  await press('Take photo');
  await settle();
  await afterDebounce();
  await press('Save');
  await settle();
}

it('E2E-9: a known barcode opens the review at its serving size, with the data licence', async () => {
  await launch();
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Barcode');
  await fireEvent.changeText(screen.getByLabelText('Or type the barcode number'), '0 12345 67890 5');
  await press('Look up');
  await settle();
  expect(await screen.findByText('White rice, cooked (Acme)')).toBeTruthy();
  expect(screen.getByText('Open Food Facts (ODbL)')).toBeTruthy();
  await afterDebounce();
  await press('Save');
  await settle();
  expect(mockServer.current.puts[0]?.body).toMatchObject({ source: 'barcode', items: [{ food_id: RICE.id, quantity_g: 150 }] });
});

it('an unknown barcode, a bad number and no connection each say what to do instead', async () => {
  await launch();
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Barcode');
  const lookUp = async (code: string) => {
    await fireEvent.changeText(screen.getByLabelText('Or type the barcode number'), code);
    await press('Look up');
    await settle();
  };
  await lookUp('4006381333931');
  expect(screen.getByText(/We don't have this product yet/)).toBeTruthy();
  await lookUp('123');
  expect(screen.getByText(/That isn't a barcode we can read/)).toBeTruthy();
  mockServer.current.online = false;
  await lookUp('00012345678905');
  expect(screen.getByText(/Barcodes need a connection/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Search instead' })).toBeTruthy();
});

it('edits a logged meal: one PUT with its row_version, the same item ids, and Today follows', async () => {
  await launch();
  await logChickenByPhoto();
  const first = mockServer.current.puts[0]!.body;
  await press(/Lunch|Breakfast|Dinner|Snack/);
  await settle();
  expect(await screen.findByRole('header', { name: 'Edit meal' })).toBeTruthy();
  await afterDebounce();
  for (let i = 0; i < 4; i += 1) await press('Less Portion');
  await afterDebounce();
  await press('Save');
  await settle();
  expect(mockServer.current.puts).toHaveLength(2);
  const edit = mockServer.current.puts[1]!;
  expect(edit.body).toMatchObject({ id: first.id, row_version: 2, items: [{ id: first.items[0]!.id, quantity_g: 180, recognition_id: 'rec-1' }] });
  expect(edit.key).not.toBe(mockServer.current.puts[0]!.key);
  // 180 g of chicken at 165 kcal per 100 g is 297 kcal: 1,703 left of 2,000.
  expect(await screen.findByRole('progressbar', { name: '1,703 kilocalories left of 2,000' })).toBeTruthy();
});

it('deletes a meal offline: hidden from Today at once, removed on the server once online', async () => {
  await launch();
  await logChickenByPhoto();
  expect(await screen.findByRole('progressbar', { name: '1,670 kilocalories left of 2,000' })).toBeTruthy();
  mockServer.current.online = false;
  await press(/Lunch|Breakfast|Dinner|Snack/);
  await settle();
  await press('Delete meal');
  await press('Delete');
  await settle();
  expect(await screen.findByRole('progressbar', { name: '2,000 kilocalories left of 2,000' })).toBeTruthy();
  expect(screen.queryByText('Chicken breast, grilled')).toBeNull();
  expect(mockServer.current.meals.size).toBe(1);

  mockServer.current.online = true;
  await act(async () => {
    const { outbox, engine } = await currentOffline();
    await outbox.wake();
    await engine.syncNow();
  });
  await settle();
  expect(mockServer.current.meals.size).toBe(0);
  expect(mockServer.current.deletes).toHaveLength(1);
  expect(await screen.findByText('Nothing logged yet today')).toBeTruthy();
});

it('history lists meals by day, newest first, and opens the editor', async () => {
  const at = (day: string, hour: number) => `${day}T${String(hour).padStart(2, '0')}:00:00+00:00`;
  for (const [i, day, hour] of [[1, '2026-10-30', 8], [2, '2026-10-30', 13], [3, '2026-11-01', 19]] as const) {
    const id = `0190f000-0000-7000-8000-00000000000${i}`;
    mockServer.current.meals.set(id, { id, row_version: 1, local_date: day, meal_type: 'lunch', occurred_at: at(day, hour), source: 'search',
                                      items: [{ id: `${id.slice(0, -1)}9`, food_id: RICE.id, display_name: RICE.name, quantity_g: 100, cooking_method: 'none' }] });
  }
  await launch();
  await press('History');
  await settle();
  const headers = screen.getAllByRole('header').map((h) => h.props.children);
  expect(headers.filter((h) => typeof h === 'string' && /October|November/.test(h))).toEqual(['Sunday, November 1', 'Friday, October 30']);
  expect(screen.getAllByText('260 kcal')).toHaveLength(1); // the 30th: two meals of 130
  await fireEvent.press(screen.getAllByRole('button', { name: /Lunch: White rice, cooked/ })[0]!);
  await settle();
  expect(await screen.findByRole('header', { name: 'Edit meal' })).toBeTruthy();
});

const small = () => touchTargets(screen).filter((t) => !String(t.label).includes(', tab, ') && (t.height < 44 || (t.width > 0 && t.width < 44)));
const unscalable = () => textScaling(screen).filter((x) => x.allow === false || (typeof x.max === 'number' && x.max < 2));

it('Barcode, the editor and History: 44 pt targets, text that scales to 200%', async () => {
  await launch();
  await logChickenByPhoto();
  await fireEvent.press(screen.getByRole('button', { name: 'Log food' }));
  await press('Barcode');
  await settle();
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
  await press('Close');
  await settle();
  await press(/Lunch|Breakfast|Dinner|Snack/);
  await settle();
  await screen.findByRole('header', { name: 'Edit meal' });
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
  await press('Close');
  await press('History');
  await settle();
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
});

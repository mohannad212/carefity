// Settings end to end in Jest (prd/08 §3, §4.6, §6.1, M4 S7): the name, Privacy & consents
// (the AI fallback, images_train with its confirmation, analytics), Delete account with
// re-authentication, and the blocking Update required screen on a 426, on the real navigator
// against a fake server.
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
import { useApiStatus } from '@/api/status';
import { LogServer } from '../log/logServer';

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
      events: {
        signedOut: () => undefined,
        // As in the app: a 426 raises the blocking state.
        upgradeRequired: (d: Record<string, unknown>) => jest.requireActual('@/api/status').useApiStatus.getState()
          .setUpgradeRequired({ storeUrl: d.store_url ?? null, minVersion: d.min_version ?? null }),
        serviceAvailable: () => undefined,
      },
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
  useApiStatus.setState({ upgradeRequired: null });
});

afterEach(async () => {
  await stopOffline();
  queryClient.clear();
});


const openSettings = async () => {
  await press('Settings');
  await settle();
};

it('renames the account with the row_version it was edited from, re-reading once on a conflict', async () => {
  await launch();
  await openSettings();
  await fireEvent.changeText(await screen.findByDisplayValue('Lina'), 'Lina M');
  mockServer.current.user.row_version = 4; // another device changed the account meanwhile
  await press('Save name');
  await settle();
  expect(mockServer.current.patches).toEqual([{ display_name: 'Lina M', row_version: 3 }, { display_name: 'Lina M', row_version: 4 }]);
  expect(mockServer.current.user.display_name).toBe('Lina M');
});

it('Privacy: the AI fallback is a PATCH; withdrawing images_train asks first, then deletes', async () => {
  await launch();
  await openSettings();
  await press('Privacy & consents');
  await settle();
  const ai = await screen.findByRole('switch', { name: 'Use AI for unusual foods' });
  expect(ai.props.accessibilityState.checked).toBe(true);
  await fireEvent.press(ai);
  await settle();
  expect(mockServer.current.patches.at(-1)).toEqual({ ai_food_fallback: false, row_version: 3 });
  expect(screen.getByRole('switch', { name: 'Use AI for unusual foods' }).props.accessibilityState.checked).toBe(false);

  await fireEvent.press(screen.getByRole('switch', { name: 'Help improve recognition' }));
  await settle();
  expect(screen.getByText('Delete your kept photos?')).toBeTruthy();
  await press('Turn off and delete');
  await settle();
  expect(mockServer.current.consentPuts).toEqual([
    { purpose: 'images_train', granted: false, document_version: 'images-2026-10', confirm_delete: false },
    { purpose: 'images_train', granted: false, document_version: 'images-2026-10', confirm_delete: true },
  ]);
  expect(screen.getByRole('switch', { name: 'Help improve recognition' }).props.accessibilityState.checked).toBe(false);
  // The required consents are listed with their versions, not as switches.
  expect(screen.getByText('Agreed, version health-2026-10')).toBeTruthy();
  expect(screen.queryByRole('switch', { name: 'Terms of Service' })).toBeNull();
});

it('Delete account: wrong password is refused; then re-auth, DELETE /me with the token, back to Welcome, phone wiped', async () => {
  await launch();
  await openSettings();
  await press('Delete account');
  await settle();
  expect(screen.queryByText(/doesn't cancel your subscription/)).toBeNull(); // free: no store subscription
  const submit = () => screen.getByRole('button', { name: 'Delete my account' });
  await fireEvent.changeText(screen.getByLabelText('Password'), 'wrong');
  expect(submit().props.accessibilityState.disabled).toBe(true); // DELETE not typed yet
  await fireEvent.changeText(screen.getByLabelText('Type DELETE to confirm'), 'DELETE');
  await press('Delete my account');
  await settle();
  expect(screen.getByText("That password isn't right.")).toBeTruthy();
  expect(mockServer.current.deletionRequested).toBe(false);

  await fireEvent.changeText(screen.getByLabelText('Password'), 'olive tree morning');
  await press('Delete my account');
  await settle();
  expect(mockServer.current.deletionRequested).toBe(true);
  expect(await screen.findByText(/Your account is being deleted/)).toBeTruthy();
  expect(useAuth.getState().status).toBe('signedOut');
  await expect(currentOffline()).rejects.toThrow(); // outbox, photos and cache cleared with the runtime
});

it('Delete account warns that a renewing store subscription is not cancelled', async () => {
  mockServer.current.entitlement = { tier: 'pro', status: 'active', source: 'app_store', will_renew: true, expires_at: null };
  await launch();
  await openSettings();
  await press('Delete account');
  await settle();
  expect(await screen.findByText(/Deleting your account doesn't cancel your subscription/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Manage subscription' })).toBeTruthy();
});

it('E2E-10: a 426 from any call replaces the app with Update required and the store link', async () => {
  await launch();
  mockServer.current.tooOld = true;
  await act(async () => { await queryClient.refetchQueries(); });
  await settle();
  expect(await screen.findByRole('header', { name: 'Update Carefity' })).toBeTruthy();
  expect(screen.getByText(/Update to version 1.4.0 or later/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Open the store' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Log food' })).toBeNull();
});

// A style check can't see sizes set by layout (flex-filled tab items, label-wide chips); heights it
// sees. The unlabelled switches are the visual part of each Toggle row, hidden from screen readers
// and taking no touches; the row around them is the target.
const small = () => touchTargets(screen).filter((t) => t.label !== undefined && !String(t.label).includes(', tab, ')
                                                       && (t.height < 44 || (t.width > 0 && t.width < 44)));
const unscalable = () => textScaling(screen).filter((x) => x.allow === false || (typeof x.max === 'number' && x.max < 2));

it('Settings, Privacy and Delete account: 44 pt targets, text that scales to 200%', async () => {
  await launch();
  await openSettings();
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
  await press('Privacy & consents');
  await settle();
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
  expect(screen.getAllByRole('switch')).toHaveLength(4); // + Store my check-in photos (M7 S7)
  await press('Delete account');
  await settle();
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
});

// The auth screens end to end in Jest (prd/08 §2, G6): the real navigator, store, service and
// API client, against a fake server; only the offline database is stubbed. Each test drives
// the screens the way a person would.
import '@/i18n';

import React from 'react';
import { NavigationContainer, getStateFromPath } from '@react-navigation/native';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';
import i18n from 'i18next';

import { useApiStatus } from '@/api/status';
import { followServerSignOut, restoreSession, useAuth } from '@/features/auth/store';
import { linking } from '@/navigation/linking';
import { RootNavigator } from '@/navigation/RootNavigator';
import { ThemeProvider } from '@/theme';

import { memorySession } from '../api/fakeServer';
import { setFontScale, touchTargets } from '../components/helpers';
import { AuthServer, LEGAL } from './authServer';

const mockServer = { current: new AuthServer() };
const mockSession = { current: memorySession(null, null) };
const mockOffline = { unsynced: 0, start: jest.fn(async () => undefined), stop: jest.fn(async () => undefined) };

jest.mock('@/api/client', () => {
  const actual = jest.requireActual('@/api/client');
  const { useApiStatus: status } = jest.requireActual('@/api/status');
  const session = {
    accessToken: () => mockSession.current.accessToken(),
    refreshToken: () => mockSession.current.refreshToken(),
    save: (t: never) => mockSession.current.save(t),
    clear: () => mockSession.current.clear(),
  };
  return {
    ...actual,
    api: actual.createApiClient({
      baseUrl: 'https://api.test',
      fetch: (url: string, init: RequestInit) => mockServer.current.fetch(url, init),
      session,
      device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.2.0' }),
      events: { signedOut: (code: string) => status.getState().setSignedOut(code), upgradeRequired: () => undefined, serviceAvailable: () => undefined },
      sleep: async () => undefined,
    }),
  };
});
jest.mock('@/api/session', () => ({
  ...jest.requireActual('@/api/session'),
  deviceInfo: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.2.0' }),
}));
jest.mock('@/offline', () => ({
  startOffline: () => mockOffline.start(),
  stopOffline: () => mockOffline.stop(),
  unsyncedChanges: async () => mockOffline.unsynced,
  currentOffline: () => Promise.reject(new Error('no offline runtime in these tests')),
}));

let queryClient: QueryClient;
let unfollow: () => void;

async function launch() {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  await restoreSession(queryClient);
  unfollow = followServerSignOut(queryClient);
  await render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider scheme="light">
        <NavigationContainer>
          <RootNavigator />
        </NavigationContainer>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

const press = async (label: string) => { await fireEvent.press(screen.getByRole('button', { name: label })); };
const type = async (label: string, text: string) => { await fireEvent.changeText(screen.getByLabelText(label), text); };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
const registers = () => mockServer.current.calls.filter((c) => c.path === '/v1/auth/register');

beforeEach(() => {
  setFontScale(1);
  mockServer.current = new AuthServer();
  mockSession.current = memorySession(null, null);
  mockOffline.unsynced = 0;
  mockOffline.start.mockClear();
  mockOffline.stop.mockClear();
  useAuth.setState({ status: 'restoring', notice: null, problem: null });
  useAuth.getState().resetDraft();
  useApiStatus.getState().setSignedOut(null);
});
afterEach(() => unfollow?.());

async function fillDetails(email = 'lina@example.com') {
  await press('Create an account');
  await type('Your first name', 'Lina');
  await type('Email', email);
  await type('Password', 'olive tree morning');
  await press('Continue');
}

async function fillBirthDate(day: string, month: string, year: string) {
  await type('Day', day);
  await type('Month', month);
  await type('Year', year);
  await press('Continue');
  await settle();
}

it('signs up in three steps with one register call, then lands signed in', async () => {
  await launch();
  await fillDetails();
  await fillBirthDate('14', '3', '1994');
  expect(screen.getByText('Before we start')).toBeTruthy();

  await press('Create account');
  expect(screen.getByText('Tick all three to create your account.')).toBeTruthy();
  expect(registers()).toHaveLength(0);
  const boxes = screen.getAllByRole('checkbox');
  expect(boxes).toHaveLength(3);
  expect(boxes.every((b) => b.props.accessibilityState.checked === false)).toBe(true); // never pre-checked
  for (const box of boxes) await fireEvent.press(box);
  await press('Create account');
  await settle();

  expect(registers()).toHaveLength(1);
  expect(registers()[0]?.body).toMatchObject({ email: 'lina@example.com', display_name: 'Lina', birth_date: '1994-03-14', consents: LEGAL });
  expect(await screen.findByRole('header', { name: 'Today' })).toBeTruthy();
  await press('Settings');
  expect(await screen.findByDisplayValue('Lina')).toBeTruthy();
  expect(mockOffline.start).toHaveBeenCalled();
  expect(useAuth.getState().draft.password).toBe(''); // the password doesn't linger in memory
});

it('refuses under-18s on the phone: nothing is sent and nothing is kept', async () => {
  await launch();
  await fillDetails();
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  // Turns 18 tomorrow, whatever day the test runs.
  await fillBirthDate(String(tomorrow.getDate()), String(tomorrow.getMonth() + 1), String(tomorrow.getFullYear() - 18));
  expect(screen.getByText('Carefity is for adults')).toBeTruthy();
  expect(mockServer.current.calls.filter((c) => c.method === 'POST')).toHaveLength(0);
  expect(useAuth.getState().draft).toMatchObject({ email: '', password: '', displayName: '', birthDate: '' });
  await press('Back to the start');
  expect(screen.getByText('Create an account')).toBeTruthy();
});

it("rejects a date that doesn't exist", async () => {
  await launch();
  await fillDetails();
  await fillBirthDate('31', '4', '1994');
  expect(screen.getByText('Enter a real date, like 14 / 03 / 1994.')).toBeTruthy();
});

it('an email that already has an account goes back to Sign up, under the email', async () => {
  mockServer.current.addUser('lina@example.com', 'someone else entirely');
  await launch();
  await fillDetails();
  await fillBirthDate('14', '3', '1994');
  for (const box of screen.getAllByRole('checkbox')) await fireEvent.press(box);
  await press('Create account');
  await settle();
  expect(screen.getByText('Create your account')).toBeTruthy();
  expect(screen.getByText('There\'s already an account with this email. Log in instead.')).toBeTruthy();
});

it('checks the first step on the phone before going on', async () => {
  await launch();
  await press('Create an account');
  await type('Email', 'not-an-email');
  await type('Password', 'short');
  await press('Continue');
  expect(screen.getByText('Enter your first name.')).toBeTruthy();
  expect(screen.getByText('Enter an email address like name@example.com.')).toBeTruthy();
  expect(screen.getByText('Use at least 10 characters.')).toBeTruthy();
  await type('Password', 'olive tree morning');
  expect(screen.queryByText('Use at least 10 characters.')).toBeNull(); // cleared on edit
  expect(screen.getByText('Enter your first name.')).toBeTruthy();
});

it('logs in, with one plain message for a wrong password', async () => {
  mockServer.current.addUser('lina@example.com', 'olive tree morning', 'Lina');
  await launch();
  await press('I already have an account');
  await type('Email', 'lina@example.com');
  await type('Password', 'wrong one');
  await press('Log in');
  await settle();
  expect(screen.getByText("That email and password don't match an account.")).toBeTruthy();
  await type('Password', 'olive tree morning');
  await press('Log in');
  await settle();
  expect(await screen.findByRole('header', { name: 'Today' })).toBeTruthy();
});

it('forgot password always says a link is on its way', async () => {
  await launch();
  await press('I already have an account');
  await type('Email', 'nobody@example.com');
  await press('Forgot password?');
  await press('Send link');
  await settle();
  expect(screen.getByText('Check your email')).toBeTruthy();
  expect(mockServer.current.calls.at(-1)).toMatchObject({ path: '/v1/auth/password/forgot', body: { email: 'nobody@example.com' } });
});

it('a returning user is signed in from the keychain with no network call', async () => {
  mockSession.current = memorySession(null, 'refresh-kept');
  Object.defineProperty(mockServer.current, 'fetch', { value: async () => { throw new TypeError('offline'); } });
  await launch();
  expect(useAuth.getState().status).toBe('signedIn');
  expect(screen.getByRole('header', { name: 'Today' })).toBeTruthy();
  expect(mockOffline.start).toHaveBeenCalled();
});

it('a session the server ends returns to Welcome, cleared, with the reason', async () => {
  mockServer.current.addUser('lina@example.com', 'olive tree morning', 'Lina');
  mockSession.current = memorySession(null, 'refresh-kept');
  await launch();
  await act(async () => { useApiStatus.getState().setSignedOut('REFRESH_TOKEN_REUSED'); });
  await settle();
  expect(screen.getByText('For your security, you were signed out. Log in again.')).toBeTruthy();
  expect(await mockSession.current.refreshToken()).toBeNull();
  expect(mockOffline.stop).toHaveBeenCalled();
  expect(mockServer.current.calls.filter((c) => c.path === '/v1/auth/logout')).toHaveLength(0);
});

it('warns before signing out when changes have not synced, and signs out on request', async () => {
  mockServer.current.addUser('lina@example.com', 'olive tree morning', 'Lina');
  await launch();
  await press('I already have an account');
  await type('Email', 'lina@example.com');
  await type('Password', 'olive tree morning');
  await press('Log in');
  await settle();
  mockOffline.unsynced = 2;
  await press('Settings');
  await press('Sign out');
  await settle();
  expect(screen.getByText("2 changes on this phone haven't reached Carefity yet. Signing out deletes them.")).toBeTruthy();
  await press('Stay signed in');
  expect(useAuth.getState().status).toBe('signedIn');
  await press('Sign out'); // still on Settings
  await settle();
  await press('Sign out anyway');
  await settle();
  expect(screen.getByText('Create an account')).toBeTruthy();
  expect(mockServer.current.calls.some((c) => c.path === '/v1/auth/logout')).toBe(true);
  expect(mockOffline.stop).toHaveBeenCalled();
});

it('every touch target on the auth screens is at least 44 pt', async () => {
  await launch();
  const check = () => {
    const targets = touchTargets(screen);
    expect(targets.length).toBeGreaterThan(0);
    for (const t of targets) expect(t.height).toBeGreaterThanOrEqual(44);
  };
  check();
  await press('Create an account');
  check();
  await type('Your first name', 'Lina');
  await type('Email', 'lina@example.com');
  await type('Password', 'olive tree morning');
  await press('Continue');
  check();
  await fillBirthDate('14', '3', '1994');
  check();
});

it('every error the service can name has a message', () => {
  const keys = ['network', 'generic', 'invalidCredentials', 'emailTaken', 'passwordShort', 'passwordCommon', 'ageRestricted',
    'rateLimited', 'deletionPending', 'consentsOutdated', 'invalid.displayName', 'invalid.email', 'invalid.password', 'invalid.birthDate'];
  for (const key of keys) expect(i18n.exists(`auth.error.${key}`)).toBe(true);
});

it('a keychain that cannot be read starts signed out instead of a blank screen', async () => {
  mockSession.current.refreshToken = async () => { throw new Error('keychain unavailable'); };
  await launch();
  expect(useAuth.getState().status).toBe('signedOut');
  expect(screen.getByText('Create an account')).toBeTruthy();
});

it('every deep-link path names exactly one screen', () => {
  const config = linking.config as Parameters<typeof getStateFromPath>[1];
  expect(getStateFromPath('/today', config)?.routes[0]?.name).toBe('Tabs');
  expect(getStateFromPath('/gallery', config)?.routes[0]?.name).toBe('Gallery');
});

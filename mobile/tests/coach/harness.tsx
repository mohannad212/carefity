// Launching the real app for the coach tests: the navigator, the query cache and the offline
// layer, signed in. Each test file mocks `@/api/client` onto its own `CoachServer` (jest.mock is
// hoisted per file, so the mock can't live here).
import '@/i18n';

import React from 'react';
import { NavigationContainer } from '@react-navigation/native';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { useAuth } from '@/features/auth/store';
import { recovery, useCoachChat } from '@/features/coach/chat';
import { useLog } from '@/features/log/store';
import { RootNavigator } from '@/navigation/RootNavigator';
import { startOffline, stopOffline } from '@/offline';
import { ThemeProvider } from '@/theme';

export let queryClient: QueryClient;

export const settle = () => act(async () => { for (let i = 0; i < 12; i += 1) await new Promise((r) => setTimeout(r, 0)); });

export const press = async (name: string | RegExp) => {
  await fireEvent.press(await screen.findByRole('button', { name }));
  await settle();
};

export async function launch() {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  useAuth.getState().setStatus('signedIn');
  useLog.setState({ drafts: {}, sheetOpen: false });
  useCoachChat.getState().reset();
  recovery.tries = 3;
  recovery.delayMs = 0;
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

export async function openCoach() {
  await fireEvent.press(screen.getByText('Coach'));
  await settle();
}

export async function type(text: string) {
  await fireEvent.changeText(screen.getByLabelText('Message your coach'), text);
}

export async function send(text: string) {
  await type(text);
  await press('Send');
}

export async function teardown() {
  await stopOffline();
  queryClient.clear();
}

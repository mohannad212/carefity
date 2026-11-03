// The app root: i18n, the query cache (persisted), the offline outbox, the theme, safe areas
// and navigation.
import './i18n';

import React, { useEffect } from 'react';
import { DarkTheme, DefaultTheme, NavigationContainer } from '@react-navigation/native';
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { api } from '@/api/client';
import { connectQueryLifecycle, createQueryClient, persistOptions } from '@/api/queryClient';
import { RootNavigator } from '@/navigation/RootNavigator';
import { startOffline } from '@/offline';
import { ThemeProvider, useTheme } from '@/theme';

const linking = { prefixes: ['carefity://'] }; // the full map arrives with the screens (prd/08 §2)

function Themed() {
  const theme = useTheme();
  const base = theme.scheme === 'dark' ? DarkTheme : DefaultTheme;
  const navTheme = {
    ...base,
    colors: { ...base.colors, background: theme.colors.background, card: theme.colors.surface,
              text: theme.colors.onSurface, border: theme.colors.border, primary: theme.colors.accent },
  };
  return (
    <NavigationContainer theme={navTheme} linking={linking}>
      <StatusBar style={theme.scheme === 'dark' ? 'light' : 'dark'} />
      <RootNavigator />
    </NavigationContainer>
  );
}

const queryClient = createQueryClient();
connectQueryLifecycle();

export default function App() {
  useEffect(() => {
    // A returning user syncs from the start; sign-in (S5) starts it for a new session.
    void api.session.refreshToken().then((token) => (token ? startOffline(queryClient) : null));
  }, []);
  return (
    <PersistQueryClientProvider client={queryClient} persistOptions={persistOptions}>
      <SafeAreaProvider>
        <ThemeProvider>
          <Themed />
        </ThemeProvider>
      </SafeAreaProvider>
    </PersistQueryClientProvider>
  );
}

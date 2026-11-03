// The app root: i18n, the query cache (persisted), the theme, safe areas and navigation. The
// offline outbox (S3) joins here.
import './i18n';

import React from 'react';
import { DarkTheme, DefaultTheme, NavigationContainer } from '@react-navigation/native';
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { connectQueryLifecycle, createQueryClient, persistOptions } from '@/api/queryClient';
import { RootNavigator } from '@/navigation/RootNavigator';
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

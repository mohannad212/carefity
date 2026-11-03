// The app root: i18n, the fonts, the query cache (persisted), the offline outbox, the theme,
// safe areas and navigation.
import './i18n';

import React, { useEffect } from 'react';
import { DarkTheme, DefaultTheme, NavigationContainer } from '@react-navigation/native';
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { connectQueryLifecycle, createQueryClient, persistOptions } from '@/api/queryClient';
import { linking } from '@/navigation/linking';
import { RootNavigator } from '@/navigation/RootNavigator';
import { followServerSignOut, restoreSession } from '@/features/auth/store';
import { ThemeProvider, useTheme } from '@/theme';
import { useAppFonts } from '@/theme/fonts';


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
  const fontsReady = useAppFonts();
  useEffect(() => {
    // A returning user is signed in from the keychain (and syncs); a session the server ends
    // returns them to Welcome.
    void restoreSession(queryClient);
    return followServerSignOut(queryClient);
  }, []);
  if (!fontsReady) return null; // the native splash stays up meanwhile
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

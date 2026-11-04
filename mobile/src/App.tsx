// The app root: i18n, error reporting, the fonts, the query cache (persisted), the offline
// outbox, analytics, the theme, safe areas and navigation (with screen views tracked by route
// name only).
import './i18n';

import React, { useEffect, useRef } from 'react';
import { DarkTheme, DefaultTheme, NavigationContainer, createNavigationContainerRef } from '@react-navigation/native';
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { AnalyticsBridge } from '@/analytics/AnalyticsBridge';
import { track } from '@/analytics/posthog';
import { connectQueryLifecycle, createQueryClient, persistOptions } from '@/api/queryClient';
import { initSentry } from '@/errors/sentry';
import { ServiceBanner } from '@/features/system/ServiceBanner';
import { linking } from '@/navigation/linking';
import { RootNavigator } from '@/navigation/RootNavigator';
import { followServerSignOut, restoreSession } from '@/features/auth/store';
import { ThemeProvider, useTheme } from '@/theme';
import { useAppFonts } from '@/theme/fonts';


initSentry();

const navigationRef = createNavigationContainerRef();

function Themed() {
  const lastRoute = useRef<string | null>(null);
  const onRoute = () => {
    const name = navigationRef.getCurrentRoute()?.name ?? null;
    if (name && name !== lastRoute.current) track('$screen', { $screen_name: name });
    lastRoute.current = name;
  };
  const theme = useTheme();
  const base = theme.scheme === 'dark' ? DarkTheme : DefaultTheme;
  const navTheme = {
    ...base,
    colors: { ...base.colors, background: theme.colors.background, card: theme.colors.surface,
              text: theme.colors.onSurface, border: theme.colors.border, primary: theme.colors.accent },
  };
  return (
    <NavigationContainer ref={navigationRef} theme={navTheme} linking={linking} onReady={onRoute} onStateChange={onRoute}>
      <StatusBar style={theme.scheme === 'dark' ? 'light' : 'dark'} />
      <ServiceBanner />
      <RootNavigator />
      <AnalyticsBridge />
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

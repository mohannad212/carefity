// The navigation tree (prd/08 §2) on React Navigation 7 (U2), chosen by who is signed in: the
// auth stack (Welcome → Sign up → Age gate → Consents, or Log in), or the app. While the session
// is being restored nothing is drawn, so the native splash stays up. Signed in, the tabs sit
// under the modal screens of the log flow (camera, review, food search).
import React from 'react';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { useTranslation } from 'react-i18next';

import { Button } from '@/components';

import { AgeGateScreen, AgeRefusedScreen } from '@/features/auth/AgeGateScreen';
import { ConsentsScreen } from '@/features/auth/ConsentsScreen';
import { ForgotPasswordScreen, LogInScreen } from '@/features/auth/LogInScreen';
import { SignUpScreen } from '@/features/auth/SignUpScreen';
import { useAuth } from '@/features/auth/store';
import { GalleryScreen } from '@/features/gallery/GalleryScreen';
import { CameraScreen } from '@/features/log/CameraScreen';
import { FoodSearchScreen } from '@/features/log/FoodSearchScreen';
import { ReviewScreen } from '@/features/log/ReviewScreen';
import { AppTabs } from '@/features/tabs/AppTabs';
import { WelcomeScreen } from '@/features/welcome/WelcomeScreen';
import { useTheme } from '@/theme';

import type { AppStackParamList, AuthStackParamList } from './types';

const Auth = createNativeStackNavigator<AuthStackParamList>();
const App = createNativeStackNavigator<AppStackParamList>();

export function RootNavigator() {
  const status = useAuth((s) => s.status);
  if (status === 'restoring') return null;
  return status === 'signedIn' ? <AppStack /> : <AuthStack />;
}

function AuthStack() {
  const { t } = useTranslation();
  const { colors, fonts } = useTheme();
  const inner = {
    headerShown: true,
    title: '',
    headerShadowVisible: false,
    headerBackTitle: t('auth.back'),
    headerTintColor: colors.accent,
    headerStyle: { backgroundColor: colors.background },
    headerBackTitleStyle: { fontFamily: fonts.medium },
  };
  return (
    <Auth.Navigator screenOptions={{ headerShown: false }}>
      <Auth.Screen name="Welcome" component={WelcomeScreen} />
      <Auth.Screen name="SignUp" component={SignUpScreen} options={inner} />
      <Auth.Screen name="AgeGate" component={AgeGateScreen} options={inner} />
      <Auth.Screen name="Consents" component={ConsentsScreen} options={inner} />
      <Auth.Screen name="AgeRefused" component={AgeRefusedScreen} options={{ ...inner, headerBackVisible: false, gestureEnabled: false }} />
      <Auth.Screen name="LogIn" component={LogInScreen} options={inner} />
      <Auth.Screen name="ForgotPassword" component={ForgotPasswordScreen} options={inner} />
      {__DEV__ ? <Auth.Screen name="Gallery" component={GalleryScreen} /> : null}
    </Auth.Navigator>
  );
}

function AppStack() {
  const { t } = useTranslation();
  const { colors, fonts } = useTheme();
  const modal = {
    presentation: 'modal' as const,
    headerShown: true,
    title: '',
    headerShadowVisible: false,
    headerBackTitle: t('auth.back'),
    headerTintColor: colors.accent,
    headerStyle: { backgroundColor: colors.background },
    headerBackTitleStyle: { fontFamily: fonts.medium },
  };
  // A visible Close on every modal (hidden close buttons are banned, prd/08 §9).
  const modalWithClose = ({ navigation }: { navigation: { goBack(): void } }) => ({
    ...modal,
    headerLeft: () => <Button variant="ghost" label={t('sheet.close')} onPress={() => navigation.goBack()} />,
  });
  return (
    <App.Navigator screenOptions={{ headerShown: false }}>
      <App.Screen name="Tabs" component={AppTabs} />
      <App.Screen name="Camera" component={CameraScreen} options={{ presentation: 'fullScreenModal', animation: 'fade' }} />
      <App.Screen name="Review" component={ReviewScreen} options={modalWithClose} />
      <App.Screen name="FoodSearch" component={FoodSearchScreen} options={modalWithClose} />
      {__DEV__ ? <App.Screen name="Gallery" component={GalleryScreen} /> : null}
    </App.Navigator>
  );
}

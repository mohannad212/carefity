// The navigation tree (prd/08 §2) on React Navigation 7 (U2), chosen by who is signed in: the
// auth stack (Welcome → Sign up → Age gate → Consents, or Log in), or the app. While the session
// is being restored nothing is drawn, so the native splash stays up. The tabs arrive in S6.
import React from 'react';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { useTranslation } from 'react-i18next';

import { AgeGateScreen, AgeRefusedScreen } from '@/features/auth/AgeGateScreen';
import { ConsentsScreen } from '@/features/auth/ConsentsScreen';
import { ForgotPasswordScreen, LogInScreen } from '@/features/auth/LogInScreen';
import { SignUpScreen } from '@/features/auth/SignUpScreen';
import { useAuth } from '@/features/auth/store';
import { GalleryScreen } from '@/features/gallery/GalleryScreen';
import { HomeScreen } from '@/features/home/HomeScreen';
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
  return (
    <App.Navigator screenOptions={{ headerShown: false }}>
      <App.Screen name="Home" component={HomeScreen} />
      {__DEV__ ? <App.Screen name="Gallery" component={GalleryScreen} /> : null}
    </App.Navigator>
  );
}

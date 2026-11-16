// The navigation tree (prd/08 §2) on React Navigation 7 (U2), chosen by who is signed in: the
// auth stack (Welcome → Sign up → Age gate → Consents, or Log in), or the app. While the session
// is being restored nothing is drawn, so the native splash stays up. A new account goes through
// onboarding first (the chat, the summary, the screenings, the plan reveal). Signed in, the tabs sit
// under the modal screens of the log flow (camera, barcode, review, food search, meal editor)
// and the history and settings screens, and the coach's proposal review, memory and age screens. A `426` from any call replaces everything with the
// blocking Update required screen (prd/08 §6.1).
import React from 'react';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type MetaConfig, keys, useMe } from '@/api/endpoints';
import { useApiStatus } from '@/api/status';
import { Button } from '@/components';

import { AgeGateScreen, AgeRefusedScreen } from '@/features/auth/AgeGateScreen';
import { ConsentsScreen } from '@/features/auth/ConsentsScreen';
import { ForgotPasswordScreen, LogInScreen } from '@/features/auth/LogInScreen';
import { SignUpScreen } from '@/features/auth/SignUpScreen';
import { useAuth } from '@/features/auth/store';
import { AgeScreen } from '@/features/coach/AgeScreen';
import { ProposalScreen } from '@/features/coach/ProposalScreen';
import { GalleryScreen } from '@/features/gallery/GalleryScreen';
import { useOnboarding } from '@/features/onboarding/chat';
import { OnboardingChatScreen } from '@/features/onboarding/OnboardingChatScreen';
import { OnboardingFormScreen } from '@/features/onboarding/OnboardingFormScreen';
import { PlanRevealScreen } from '@/features/onboarding/PlanRevealScreen';
import { ScreeningScreen } from '@/features/onboarding/ScreeningScreen';
import { needsOnboarding } from '@/features/onboarding/service';
import { HistoryScreen } from '@/features/history/HistoryScreen';
import { BarcodeScreen } from '@/features/log/BarcodeScreen';
import { CameraScreen } from '@/features/log/CameraScreen';
import { FoodSearchScreen } from '@/features/log/FoodSearchScreen';
import { MealEditorScreen, ReviewScreen } from '@/features/log/ReviewScreen';
import { CheckinScreen } from '@/features/progress/checkin/CheckinScreen';
import { CompareScreen } from '@/features/progress/compare/CompareScreen';
import { InBodyDetailScreen } from '@/features/progress/inbody/InBodyDetailScreen';
import { InBodyReviewScreen } from '@/features/progress/inbody/InBodyReviewScreen';
import { InBodyUploadScreen } from '@/features/progress/inbody/InBodyUploadScreen';
import { DeleteAccountScreen } from '@/features/settings/DeleteAccountScreen';
import { MemoryScreen } from '@/features/settings/MemoryScreen';
import { PrivacyScreen } from '@/features/settings/PrivacyScreen';
import { SettingsScreen } from '@/features/settings/SettingsScreen';
import { UpdateRequiredScreen } from '@/features/system/UpdateRequiredScreen';
import { AppTabs } from '@/features/tabs/AppTabs';
import { ProfileScreen } from '@/features/train/ProfileScreen';
import { SwapScreen } from '@/features/train/SwapScreen';
import { WorkoutScreen } from '@/features/train/WorkoutScreen';
import { ExercisePickerScreen } from '@/features/train/ExercisePickerScreen';
import { WelcomeScreen } from '@/features/welcome/WelcomeScreen';
import { useTheme } from '@/theme';

import type { AppStackParamList, AuthStackParamList, OnboardingStackParamList } from './types';

const Auth = createNativeStackNavigator<AuthStackParamList>();
const App = createNativeStackNavigator<AppStackParamList>();
const Onboarding = createNativeStackNavigator<OnboardingStackParamList>();

export function RootNavigator() {
  const status = useAuth((s) => s.status);
  const required = useApiStatus((s) => s.upgradeRequired);
  const queryClient = useQueryClient();
  if (required) return <UpdateRequiredScreen required={required} config={queryClient.getQueryData<MetaConfig>(keys.config)} />;
  if (status === 'restoring') return null;
  return status === 'signedIn' ? <SignedIn /> : <AuthStack />;
}

/** Onboarding until it's done (prd/08 §2); the app after. The app is never held for `/me`: a
 *  returning user opens straight from the keychain, offline or on a slow network, and an account
 *  that still needs onboarding switches to it as soon as `/me` says so. */
function SignedIn() {
  const me = useMe();
  const revealing = useOnboarding((s) => s.revealing);
  return needsOnboarding(me.data) || revealing ? <OnboardingStack /> : <AppStack />;
}

function OnboardingStack() {
  const { t } = useTranslation();
  const { colors, fonts } = useTheme();
  const pushed = {
    headerShown: true,
    title: '',
    headerShadowVisible: false,
    headerBackTitle: t('auth.back'),
    headerTintColor: colors.accent,
    headerStyle: { backgroundColor: colors.background },
    headerBackTitleStyle: { fontFamily: fonts.medium },
  };
  return (
    <Onboarding.Navigator screenOptions={{ headerShown: false }}>
      <Onboarding.Screen name="OnboardingChat" component={OnboardingChatScreen} />
      <Onboarding.Screen name="OnboardingForm" component={OnboardingFormScreen} options={pushed} />
      <Onboarding.Screen name="OnboardingScreening" component={ScreeningScreen} options={pushed} />
      <Onboarding.Screen name="PlanReveal" component={PlanRevealScreen}
                         options={{ ...pushed, headerBackVisible: false, gestureEnabled: false }} />
    </Onboarding.Navigator>
  );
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
  const pushed = { ...modal, presentation: 'card' as const };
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
      <App.Screen name="Barcode" component={BarcodeScreen} options={modalWithClose} />
      <App.Screen name="MealEditor" component={MealEditorScreen} options={modalWithClose} />
      <App.Screen name="History" component={HistoryScreen} options={pushed} />
      <App.Screen name="Settings" component={SettingsScreen} options={pushed} />
      <App.Screen name="TrainingProfile" component={ProfileScreen} options={pushed} />
      <App.Screen name="Workout" component={WorkoutScreen} options={(props) => ({ ...modalWithClose(props), gestureEnabled: false })} />
      <App.Screen name="Privacy" component={PrivacyScreen} options={pushed} />
      <App.Screen name="Checkin" component={CheckinScreen} options={modalWithClose} />
      <App.Screen name="InBodyUpload" component={InBodyUploadScreen} options={modalWithClose} />
      <App.Screen name="InBodyReview" component={InBodyReviewScreen} options={modalWithClose} />
      <App.Screen name="InBodyDetail" component={InBodyDetailScreen} options={pushed} />
      <App.Screen name="CheckinCompare" component={CompareScreen} options={pushed} />
      <App.Screen name="DeleteAccount" component={DeleteAccountScreen} options={pushed} />
      <App.Screen name="CoachProposal" component={ProposalScreen} options={modalWithClose} />
      <App.Screen name="CoachMemory" component={MemoryScreen} options={pushed} />
      <App.Screen name="CoachAge" component={AgeScreen} options={pushed} />
      <App.Screen name="SwapExercise" component={SwapScreen} options={pushed} />
      <App.Screen name="ExercisePicker" component={ExercisePickerScreen} options={modalWithClose} />
      {__DEV__ ? <App.Screen name="Gallery" component={GalleryScreen} /> : null}
    </App.Navigator>
  );
}

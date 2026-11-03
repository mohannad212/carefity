// The navigation tree (prd/08 §2) on React Navigation 7 (U2). S1 has the Welcome screen only;
// the auth, onboarding and tab stacks arrive with their steps.
import React from 'react';
import { createNativeStackNavigator } from '@react-navigation/native-stack';

import { GalleryScreen } from '@/features/gallery/GalleryScreen';
import { WelcomeScreen } from '@/features/welcome/WelcomeScreen';

export type RootStackParamList = {
  Welcome: undefined;
  /** Development builds only: the S4 component gallery. */
  Gallery: undefined;
};

const Stack = createNativeStackNavigator<RootStackParamList>();

export function RootNavigator() {
  return (
    <Stack.Navigator screenOptions={{ headerShown: false }}>
      <Stack.Screen name="Welcome" component={WelcomeScreen} />
      {__DEV__ ? <Stack.Screen name="Gallery" component={GalleryScreen} /> : null}
    </Stack.Navigator>
  );
}

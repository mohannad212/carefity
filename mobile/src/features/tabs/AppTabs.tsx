// The bottom tabs (prd/08 §2): Today · Train · [ + Log ] · Coach · Progress. The middle button
// opens the Log sheet instead of a screen. Coach and Progress say plainly what arrives with
// their milestones. The record celebration sits here so it can show over any tab.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { type BottomTabBarButtonProps, createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { useTranslation } from 'react-i18next';

import { AppText, Screen } from '@/components';
import { LogSheet } from '@/features/log/LogSheet';
import { useLog } from '@/features/log/store';
import { TodayScreen } from '@/features/today/TodayScreen';
import { RecordsSheet } from '@/features/train/RecordsSheet';
import { TrainScreen } from '@/features/train/TrainScreen';
import type { TabParamList } from '@/navigation/types';
import { useTheme } from '@/theme';

const Tab = createBottomTabNavigator<TabParamList>();

export function AppTabs() {
  const { t } = useTranslation();
  const { colors, fonts } = useTheme();
  return (
    <>
      <Tab.Navigator
        screenOptions={{
          headerShown: false,
          tabBarActiveTintColor: colors.accent,
          tabBarInactiveTintColor: colors.onSurfaceMuted,
          tabBarStyle: { backgroundColor: colors.surface, borderTopColor: colors.border },
          tabBarLabelStyle: { fontFamily: fonts.medium, fontSize: 12 },
          tabBarIconStyle: { display: 'none' },
          tabBarLabelPosition: 'beside-icon',
        }}
      >
        <Tab.Screen name="Today" component={TodayScreen} options={{ title: t('tabs.today') }} />
        <Tab.Screen name="Train" component={TrainScreen} options={{ title: t('tabs.train') }} />
        <Tab.Screen name="Log" component={Empty} options={{ title: t('tabs.log'), tabBarButton: (props) => <LogButton {...props} /> }} />
        <Tab.Screen name="Coach" component={CoachScreen} options={{ title: t('tabs.coach') }} />
        <Tab.Screen name="Progress" component={ProgressScreen} options={{ title: t('tabs.progress') }} />
      </Tab.Navigator>
      <LogSheet />
      <RecordsSheet />
    </>
  );
}

function LogButton({ style }: BottomTabBarButtonProps) {
  const { t } = useTranslation();
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const open = useLog((s) => s.setSheetOpen);
  return (
    <View style={[style, styles.center]}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('tabs.logA11y')}
        testID="tab-log"
        onPress={() => open(true)}
        style={({ pressed }) => [styles.center, {
          minHeight: minTouchTarget, minWidth: minTouchTarget + spacing.xl, paddingHorizontal: spacing.lg,
          borderRadius: radii.pill, backgroundColor: colors.accent, transform: [{ scale: pressed ? 0.96 : 1 }],
        }]}
      >
        <AppText variant="label" color="onAccent">{t('tabs.log')}</AppText>
      </Pressable>
    </View>
  );
}

function Empty() {
  return null;
}

function Soon({ area }: { area: 'coach' | 'progress' }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  return (
    <Screen style={{ justifyContent: 'center', gap: spacing.sm }}>
      <AppText variant="title" accessibilityRole="header">{t(`soon.${area}.title`)}</AppText>
      <AppText variant="body" color="onSurfaceMuted">{t(`soon.${area}.body`)}</AppText>
    </Screen>
  );
}

const CoachScreen = () => <Soon area="coach" />;
const ProgressScreen = () => <Soon area="progress" />;

const styles = StyleSheet.create({
  center: { alignItems: 'center', justifyContent: 'center' },
});

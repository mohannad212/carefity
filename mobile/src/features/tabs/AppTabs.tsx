// The bottom tabs (prd/08 §2): Today · Train · [ + Log ] · Coach · Progress. The middle button
// opens the Log sheet instead of a screen. Progress says plainly what arrives with its
// milestone. The record celebration sits here so it can show over any tab.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { type BottomTabBarButtonProps, createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { useTranslation } from 'react-i18next';

import { AppText, Icon, type IconName } from '@/components';
import { CoachScreen } from '@/features/coach/CoachScreen';
import { LogSheet } from '@/features/log/LogSheet';
import { useLog } from '@/features/log/store';
import { ProgressScreen } from '@/features/progress/ProgressScreen';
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
          tabBarLabelStyle: { fontFamily: fonts.medium, fontSize: 11 },
          tabBarLabelPosition: 'below-icon',
        }}
      >
        <Tab.Screen name="Today" component={TodayScreen} options={{ title: t('tabs.today'), tabBarIcon: tabIcon('today') }} />
        <Tab.Screen name="Train" component={TrainScreen} options={{ title: t('tabs.train'), tabBarIcon: tabIcon('train') }} />
        <Tab.Screen name="Log" component={Empty} options={{ title: t('tabs.log'), tabBarButton: (props) => <LogButton {...props} /> }} />
        <Tab.Screen name="Coach" component={CoachScreen} options={{ title: t('tabs.coach'), tabBarIcon: tabIcon('coach') }} />
        <Tab.Screen name="Progress" component={ProgressScreen} options={{ title: t('tabs.progress'), tabBarIcon: tabIcon('progress') }} />
      </Tab.Navigator>
      <LogSheet />
      <RecordsSheet />
    </>
  );
}

/** The tab's icon, accent when focused (the label below says the same, so colour isn't alone). */
function tabIcon(name: IconName) {
  return function TabIcon({ focused }: { focused: boolean }) {
    return <Icon name={name} size={22} color={focused ? 'accent' : 'onSurfaceMuted'} strokeWidth={focused ? 2.2 : 1.8} />;
  };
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
        style={({ pressed }) => [styles.center, styles.row, {
          minHeight: minTouchTarget, paddingLeft: spacing.md, paddingRight: spacing.lg, gap: spacing.xs,
          borderRadius: radii.pill, backgroundColor: colors.accent, transform: [{ scale: pressed ? 0.96 : 1 }],
        }]}
      >
        <Icon name="plus" size={20} color="onAccent" strokeWidth={2.4} />
        <AppText variant="label" color="onAccent">{t('tabs.log')}</AppText>
      </Pressable>
    </View>
  );
}

function Empty() {
  return null;
}


const styles = StyleSheet.create({
  center: { alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row' },
});

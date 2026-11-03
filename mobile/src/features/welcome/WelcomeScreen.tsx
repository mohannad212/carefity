// The first screen (prd/08 §2): what Carefity does, then sign up or log in. S5 wires the
// buttons to the auth flows; S4's redesign replaces this layout.
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { useTranslation } from 'react-i18next';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useTheme } from '@/theme';

export function WelcomeScreen() {
  const { t } = useTranslation();
  const theme = useTheme();
  const { colors, spacing, type, radii, minTouchTarget } = theme;
  return (
    <SafeAreaView style={[styles.fill, { backgroundColor: colors.background }]}>
      <View style={[styles.fill, { padding: spacing.xl, justifyContent: 'flex-end', gap: spacing.md }]}>
        <Text accessibilityRole="header" style={[type.display, { color: colors.onSurface }]}>
          {t('welcome.title')}
        </Text>
        <Text style={[type.body, { color: colors.onSurfaceMuted, marginBottom: spacing.xl }]}>
          {t('welcome.subtitle')}
        </Text>
        <Pressable
          accessibilityRole="button"
          style={[styles.button, { minHeight: minTouchTarget, borderRadius: radii.md, backgroundColor: colors.accent }]}
        >
          <Text style={[type.label, { color: colors.onAccent }]}>{t('welcome.getStarted')}</Text>
        </Pressable>
        <Pressable accessibilityRole="button" style={[styles.button, { minHeight: minTouchTarget }]}>
          <Text style={[type.label, { color: colors.onSurface }]}>{t('welcome.logIn')}</Text>
        </Pressable>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  button: { alignItems: 'center', justifyContent: 'center' },
});

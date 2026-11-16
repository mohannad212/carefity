// The frame every sign-up and log-in screen shares: a left-aligned title and one line under it,
// the form, then the actions at the bottom, kept above the keyboard and scrollable at 200% text.
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import React from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, View } from 'react-native';

import { AppText, Screen } from '@/components';
import { useTheme } from '@/theme';

export interface AuthLayoutProps {
  title: string;
  subtitle?: string;
  /** A message above the actions (a server error, a notice). */
  message?: string | null;
  children?: React.ReactNode;
  actions: React.ReactNode;
}

export function AuthLayout({ title, subtitle, message, children, actions }: AuthLayoutProps) {
  const { spacing } = useTheme();
  const insets = useSafeAreaInsets(); // the keyboard view measures from the safe area, not the screen top
  return (
    <Screen>
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={insets.top}>
        <ScrollView contentContainerStyle={[styles.grow, { paddingVertical: spacing.xl, gap: spacing.xl }]} keyboardShouldPersistTaps="handled">
          <View style={{ gap: spacing.sm }}>
            <AppText variant="title" accessibilityRole="header">
              {title}
            </AppText>
            {subtitle ? (
              <AppText variant="body" color="onSurfaceMuted">
                {subtitle}
              </AppText>
            ) : null}
          </View>
          {children ? <View style={{ gap: spacing.lg }}>{children}</View> : null}
          <View style={[styles.actions, { gap: spacing.md }]}>
            {message ? (
              <AppText variant="body" color="danger" accessibilityRole="alert" accessibilityLiveRegion="polite">
                {message}
              </AppText>
            ) : null}
            {actions}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  grow: { flexGrow: 1 },
  actions: { marginTop: 'auto' },
});

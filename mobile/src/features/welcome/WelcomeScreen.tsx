// The first screen (prd/08 §2): what Carefity does, then sign up or log in. The visual is the
// real CalorieRing, not a picture of one. If the server ended the last session, the reason is
// said here in plain words.
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { track } from '@/analytics/posthog';
import { AppText, Button, CalorieRing, Screen } from '@/components';
import { useAuth } from '@/features/auth/store';
import type { AuthScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

const NOTICES: Record<string, string> = {
  REFRESH_TOKEN_REUSED: 'auth.notice.reused',
  REFRESH_TOKEN_INVALID: 'auth.notice.ended',
  ACCOUNT_DELETION_PENDING: 'auth.notice.deleting',
  ACCOUNT_DELETED: 'auth.notice.deleted',
};

export function WelcomeScreen({ navigation }: AuthScreenProps<'Welcome'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const notice = useAuth((s) => s.notice);
  return (
    <Screen>
      <View style={[styles.fill, { paddingVertical: spacing.xl, gap: spacing.xl }]}>
        <View style={styles.visual} importantForAccessibility="no-hide-descendants" accessibilityElementsHidden>
          <CalorieRing eaten={1240} target={2150} size={200} />
        </View>
        <View style={{ gap: spacing.md }}>
          <AppText variant="display" accessibilityRole="header">
            {t('welcome.title')}
          </AppText>
          <AppText variant="body" color="onSurfaceMuted">
            {t('welcome.subtitle')}
          </AppText>
        </View>
        {notice ? (
          <AppText variant="body" color="warning" accessibilityRole="alert">
            {t(NOTICES[notice] ?? 'auth.notice.ended')}
          </AppText>
        ) : null}
        <View style={{ gap: spacing.sm }}>
          <Button block label={t('welcome.getStarted')} onPress={() => {
            track('signup_started', { method: 'email' });
            navigation.navigate('SignUp');
          }} />
          <Button block variant="ghost" label={t('welcome.logIn')} onPress={() => navigation.navigate('LogIn')} />
        </View>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1, justifyContent: 'flex-end' },
  visual: { flex: 1, alignItems: 'flex-start', justifyContent: 'center' },
});

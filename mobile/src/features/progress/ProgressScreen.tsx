// The Progress tab (prd/08 §2). For now it starts a check-in (prd/07 §4); the weight trend,
// InBody and the check-in vault and comparison arrive with the rest of the progress update.
import React from 'react';
import { useTranslation } from 'react-i18next';

import { AppText, Button, Screen } from '@/components';
import type { TabScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

export function ProgressScreen({ navigation }: TabScreenProps<'Progress'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  return (
    <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
      <AppText variant="title" accessibilityRole="header">{t('soon.progress.title')}</AppText>
      <AppText variant="body" color="onSurfaceMuted">{t('progress.checkinIntro')}</AppText>
      <Button label={t('progress.newCheckin')} block onPress={() => navigation.navigate('Checkin')} />
    </Screen>
  );
}

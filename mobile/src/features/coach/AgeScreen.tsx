// After the coach paused for a suspected minor (prd/05 §8.1 template E, prd/00 D3): the birth
// date, `POST /coach/age-confirmation`. An adult date lifts the pause; under 18, the account is
// closed, as at sign-up, and the app signs out.
import React, { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { keys } from '@/api/endpoints';
import { AppText, Button, Screen, TextField } from '@/components';
import { parseBirthDate } from '@/features/auth/service';
import { endSession } from '@/features/auth/store';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { coachApi } from './service';

export function AgeScreen({ navigation }: AppScreenProps<'CoachAge'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const [day, setDay] = useState('');
  const [month, setMonth] = useState('');
  const [year, setYear] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [closed, setClosed] = useState(false);

  const confirm = async () => {
    const birthDate = parseBirthDate(day, month, year, new Date());
    if (!birthDate) {
      setError(t('auth.error.invalid.birthDate'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const out = await coachApi.confirmAge(birthDate);
      if (out.status === 'confirmed') {
        void queryClient.invalidateQueries({ queryKey: keys.me });
        navigation.goBack();
      } else {
        setClosed(true);
      }
    } catch {
      setError(t('coach.age.error'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('coach.age.title')}</AppText>
        {closed ? (
          <>
            <AppText variant="body">{t('coach.age.closed')}</AppText>
            <Button block label={t('coach.age.signOut')} onPress={() => void endSession(queryClient)} />
          </>
        ) : (
          <>
            <AppText variant="body" color="onSurfaceMuted">{t('coach.age.body')}</AppText>
            <View style={[styles.row, { gap: spacing.sm }]}>
              <View style={styles.flex}><TextField label={t('auth.age.day')} value={day} onChangeText={setDay} keyboardType="number-pad" maxLength={2} /></View>
              <View style={styles.flex}><TextField label={t('auth.age.month')} value={month} onChangeText={setMonth} keyboardType="number-pad" maxLength={2} /></View>
              <View style={styles.wide}><TextField label={t('auth.age.year')} value={year} onChangeText={setYear} keyboardType="number-pad" maxLength={4} /></View>
            </View>
            {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{error}</AppText> : null}
            <Button block label={t('coach.age.confirm')} busy={busy} onPress={() => void confirm()} />
          </>
        )}
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap' },
  flex: { flex: 1, minWidth: 72 },
  wide: { flex: 1.5, minWidth: 96 },
});

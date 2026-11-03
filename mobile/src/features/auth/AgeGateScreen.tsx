// Sign up, step 2 of 3: the birth date (prd/08 §3, prd/00 D3). Three labelled number fields, so
// there is no ambiguity about which number is the day. Under 18 goes to a refusal screen and the
// draft is wiped: nothing about the person is kept or sent.
import React, { useRef, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { Button, TextField, type TextFieldRef } from '@/components';
import type { AuthScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { AuthLayout } from './AuthLayout';
import { ADULT_AGE, ageOn, parseBirthDate } from './service';
import { useAuth } from './store';

export function AgeGateScreen({ navigation }: AuthScreenProps<'AgeGate'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const saved = useAuth((s) => s.draft.birthDate);
  const [y0, m0, d0] = saved ? saved.split('-') : ['', '', ''];
  const [day, setDay] = useState(d0 ?? '');
  const [month, setMonth] = useState(m0 ?? '');
  const [year, setYear] = useState(y0 ?? '');
  const [error, setError] = useState<string | null>(null);
  const monthRef = useRef<TextFieldRef>(null);
  const yearRef = useRef<TextFieldRef>(null);

  const next = () => {
    const today = new Date();
    const birthDate = parseBirthDate(day, month, year, today);
    if (!birthDate) {
      setError(t('auth.error.invalid.birthDate'));
      return;
    }
    if (ageOn(birthDate, today) < ADULT_AGE) {
      useAuth.getState().resetDraft();
      navigation.reset({ index: 1, routes: [{ name: 'Welcome' }, { name: 'AgeRefused' }] });
      return;
    }
    useAuth.getState().updateDraft({ birthDate });
    navigation.navigate('Consents');
  };

  const clear = (set: (v: string) => void) => (v: string) => { set(v); setError(null); };
  const numeric = { keyboardType: 'number-pad' as const, returnKeyType: 'next' as const, invalid: !!error };
  return (
    <AuthLayout
      title={t('auth.age.title')}
      subtitle={t('auth.age.subtitle')}
      message={error}
      actions={<Button block label={t('auth.continue')} onPress={next} />}
    >
      <View style={[styles.row, { gap: spacing.md }]}>
        <View style={styles.part}>
          <TextField {...numeric} label={t('auth.age.day')} value={day} onChangeText={clear(setDay)} maxLength={2} autoComplete="birthdate-day" onSubmitEditing={() => monthRef.current?.focus()} />
        </View>
        <View style={styles.part}>
          <TextField {...numeric} ref={monthRef} label={t('auth.age.month')} value={month} onChangeText={clear(setMonth)} maxLength={2} autoComplete="birthdate-month" onSubmitEditing={() => yearRef.current?.focus()} />
        </View>
        <View style={styles.year}>
          <TextField {...numeric} ref={yearRef} label={t('auth.age.year')} value={year} onChangeText={clear(setYear)} maxLength={4} autoComplete="birthdate-year" returnKeyType="done" onSubmitEditing={next} />
        </View>
      </View>
    </AuthLayout>
  );
}

export function AgeRefusedScreen({ navigation }: AuthScreenProps<'AgeRefused'>) {
  const { t } = useTranslation();
  return (
    <AuthLayout
      title={t('auth.refused.title')}
      subtitle={t('auth.refused.body')}
      actions={<Button block variant="secondary" label={t('auth.refused.back')} onPress={() => navigation.popToTop()} />}
    />
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap' },
  part: { flexGrow: 1, flexBasis: 72 },
  year: { flexGrow: 2, flexBasis: 110 },
});

// InBody on Progress (prd/08 §2 "InBody summary"): the latest confirmed reading's headline
// values, a way to its full results, and adding a new one.
import React from 'react';
import { View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { AppText, Button } from '@/components';
import { formatDay } from '@/format/dates';
import { formatDecimal } from '@/format/numbers';
import type { AppStackParamList } from '@/navigation/types';
import { useTheme } from '@/theme';

import { FIELDS, inbodyKeys, listConfirmed } from './service';

const HEADLINE = ['weight_kg', 'skeletal_muscle_mass_kg', 'percent_body_fat'] as const;

export function InBodyCard() {
  const { t } = useTranslation();
  const { spacing, colors, radii } = useTheme();
  const navigation = useNavigation<NativeStackNavigationProp<AppStackParamList>>();
  const readings = useQuery({ queryKey: inbodyKeys.list, queryFn: () => listConfirmed() });
  const latest = readings.data?.[0];

  return (
    <View style={{ gap: spacing.md, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="headline">{t('inbody.title')}</AppText>
      {latest ? (
        <>
          <AppText variant="label" color="onSurfaceMuted">{t('inbody.latest', { date: formatDay(latest.local_date) })}</AppText>
          {HEADLINE.map((field) => {
            const value = latest.values[field];
            const unit = FIELDS.find(([k]) => k === field)![1];
            return value == null ? null : (
              <View key={field} style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <AppText variant="body">{t(`inbody.field.${field}`)}</AppText>
                <AppText variant="body" numeric>{`${formatDecimal(value)} ${unit}`}</AppText>
              </View>
            );
          })}
          <Button label={t('inbody.seeResults')} variant="ghost" block onPress={() => navigation.navigate('InBodyDetail', { id: latest.id })} />
        </>
      ) : (
        <AppText variant="body" color="onSurfaceMuted">{t('inbody.empty')}</AppText>
      )}
      <Button label={t('inbody.add')} variant="secondary" block onPress={() => navigation.navigate('InBodyUpload')} />
    </View>
  );
}

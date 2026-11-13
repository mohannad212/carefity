// An InBody reading's results (prd/07 §2.4): each value with its unit and the server's
// plain-language explainer (templates, no medical interpretation, B9). Pro: a trend per value
// across confirmed readings; free: a locked note in its place (prd/08 §2).
import React from 'react';
import { ScrollView, View } from 'react-native';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useMe } from '@/api/endpoints';
import { AppText, Button, Screen } from '@/components';
import { formatDay } from '@/format/dates';
import { formatDecimal } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { WeightChart } from '../weight/WeightChart';
import { FIELDS, type Field, getReading, inbodyKeys, listConfirmed } from './service';

/** One value's history across confirmed readings, oldest first (for the Pro trend). */
export function history(readings: readonly { local_date: string; values: Record<string, number | null> }[], field: Field) {
  return readings
    .filter((r) => r.values[field] != null)
    .map((r) => [r.local_date, r.values[field]!] as const)
    .sort(([a], [b]) => (a < b ? -1 : 1));
}

export function InBodyDetailScreen({ navigation, route }: AppScreenProps<'InBodyDetail'>) {
  const { id } = route.params;
  const { t } = useTranslation();
  const { spacing, colors, radii } = useTheme();
  const me = useMe();
  const tier = me.data?.entitlement.tier;
  const pro = tier != null && tier !== 'free'; // as the coach screen: anything but free is Pro
  const reading = useQuery({ queryKey: inbodyKeys.one(id), queryFn: () => getReading(id) });
  const all = useQuery({ queryKey: inbodyKeys.list, queryFn: () => listConfirmed(), enabled: pro });

  const r = reading.data;
  if (!r) {
    return (
      <Screen style={{ justifyContent: 'center' }}>
        <AppText variant="body" color={reading.isError ? 'danger' : 'onSurfaceMuted'}>
          {t(reading.isError ? 'checkin.error.generic' : 'inbody.loading')}
        </AppText>
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('inbody.resultsTitle')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">
          {t('inbody.resultsMeta', { date: formatDay(r.local_date), device: r.device_model ?? t('inbody.deviceUnknown') })}
        </AppText>
        {!pro ? (
          <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
            <AppText variant="label">{t('inbody.trendsLocked')}</AppText>
          </View>
        ) : null}
        {FIELDS.map(([field, unit]) => {
          const value = r.values[field];
          if (value == null) return null;
          const points = pro ? history(all.data ?? [], field) : [];
          return (
            <View key={field} style={{ gap: spacing.xs, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
                <AppText variant="label">{t(`inbody.field.${field}`)}</AppText>
                <AppText variant="headline" numeric>{`${formatDecimal(value)}${unit ? ` ${unit}` : ''}`}</AppText>
              </View>
              {r.explainers?.[field] ? <AppText variant="body" color="onSurfaceMuted">{r.explainers[field]}</AppText> : null}
              {points.length >= 2 ? (
                <WeightChart dots={points} trend={points} label={t('inbody.trendLabel', { field: t(`inbody.field.${field}`), count: points.length })} />
              ) : null}
            </View>
          );
        })}
        <Button label={t('checkin.done.close')} block onPress={() => navigation.goBack()} />
      </ScrollView>
    </Screen>
  );
}

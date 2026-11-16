// Weight on Progress (prd/07 §3): the chart, the weekly rate as text, the "daily weight changes"
// note when the latest weigh-in is more than 3% off the trend, and adding a weight. The
// measuring guidance shows the first time someone adds a weight, then behind an info button.
import React, { useState } from 'react';
import { View } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useMe } from '@/api/endpoints';
import { AppText, Button, Sheet, TextField } from '@/components';
import { formatDecimal, parseDecimal } from '@/format/numbers';
import { type UnitSystem, displayWeight, weightInputToKg } from '@/format/units';
import { useTheme } from '@/theme';

import { WeightChart } from './WeightChart';
import { MAX_KG, MIN_KG, fetchWeights, saveWeight, summarise, weightKeys } from './service';

export const GUIDANCE_SEEN = 'carefity.weight.guidanceSeen';

async function guidanceSeen(): Promise<boolean> {
  try {
    return (await AsyncStorage.getItem(GUIDANCE_SEEN)) === '1';
  } catch {
    return false;
  }
}

export function WeightCard() {
  const { t } = useTranslation();
  const { spacing, colors, radii } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const system: UnitSystem = me.data?.user.unit_system === 'imperial' ? 'imperial' : 'metric';
  const unit = t(system === 'metric' ? 'weight.kg' : 'weight.lb');
  const weights = useQuery({ queryKey: weightKeys.all, queryFn: () => fetchWeights() });
  const [adding, setAdding] = useState(false);
  const [showGuide, setShowGuide] = useState(false);
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const open = async () => {
    setText('');
    setError(null);
    setShowGuide(!(await guidanceSeen()));
    setAdding(true);
    try {
      await AsyncStorage.setItem(GUIDANCE_SEEN, '1');
    } catch {
      // not remembering it only means the guidance shows again
    }
  };

  const save = async () => {
    const value = parseDecimal(text);
    const kg = value == null ? NaN : weightInputToKg(value, system);
    if (!(kg >= MIN_KG && kg <= MAX_KG)) {
      setError(t('weight.range', { min: displayWeight(MIN_KG, system), max: displayWeight(MAX_KG, system), unit }));
      return;
    }
    setBusy(true);
    try {
      await saveWeight(kg);
      await queryClient.invalidateQueries({ queryKey: weightKeys.all });
      setAdding(false);
    } catch {
      setError(t('weight.saveFailed'));
    } finally {
      setBusy(false);
    }
  };

  const s = summarise(weights.data ?? []);
  const rate = s.rate == null ? null : displayWeight(Math.abs(s.rate), system);
  const latest = s.latest ? displayWeight(s.latest[1], system) : null;

  return (
    <View style={{ gap: spacing.md, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="headline">{t('weight.title')}</AppText>
      {s.dots.length === 0 ? (
        <AppText variant="body" color="onSurfaceMuted">{t('weight.empty')}</AppText>
      ) : (
        <>
          <AppText variant="display" accessibilityLabel={t('weight.latest', { value: formatDecimal(latest!), unit })}>
            {`${formatDecimal(latest!)} `}<AppText variant="headline" color="onSurfaceMuted">{unit}</AppText>
          </AppText>
          {s.dots.length > 1 ? (
            <WeightChart dots={s.dots} trend={s.trend} label={t('weight.chartLabel', { count: s.dots.length })} />
          ) : null}
          <AppText variant="body" color="onSurfaceMuted">
            {rate == null
              ? t('weight.rateSoon')
              : t(s.rate! < 0 ? 'weight.rateDown' : s.rate! > 0 ? 'weight.rateUp' : 'weight.rateFlat', { value: formatDecimal(rate), unit })}
          </AppText>
          {s.note ? <AppText variant="body" color="onSurfaceMuted">{t('weight.trendNote')}</AppText> : null}
        </>
      )}
      <Button label={t('weight.add')} variant="secondary" block onPress={() => void open()} />

      <Sheet visible={adding} title={t('weight.add')} onClose={() => setAdding(false)}>
        <View style={{ gap: spacing.md }}>
          {showGuide ? (
            <AppText variant="body" color="onSurfaceMuted">{t('weight.guidance')}</AppText>
          ) : (
            <Button label={t('weight.howTo')} variant="ghost" onPress={() => setShowGuide(true)} />
          )}
          <TextField
            label={t('weight.field', { unit })}
            value={text}
            onChangeText={setText}
            keyboardType="decimal-pad"
            error={error}
            autoFocus
          />
          <Button label={t('weight.save')} busy={busy} block onPress={() => void save()} />
        </View>
      </Sheet>
    </View>
  );
}

// The personal-record celebration (prd/08 §4.3): shown over any screen when a finished
// workout's `PUT` comes back with `progress_updates`, even if that is hours later (offline).
import React from 'react';
import { View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { useActivePlan } from '@/api/endpoints';
import { AppText, Button, Sheet } from '@/components';
import { formatDecimal } from '@/format/numbers';
import { useTheme } from '@/theme';

import { useTrain } from './store';

export function RecordsSheet() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const records = useTrain((s) => s.records);
  const dismiss = useTrain((s) => s.dismiss);
  const plan = useActivePlan();
  const names = new Map(plan.data?.sessions.flatMap((s) => s.exercises).map((e) => [e.exercise_id, e.name]) ?? []);
  return (
    <Sheet visible={records.length > 0} title={t('records.title', { count: records.length })} onClose={dismiss}>
      <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
        {records.map((r) => (
          <AppText key={r.exercise_id} variant="body" numeric>
            {t('records.line', { name: names.get(r.exercise_id) ?? t('records.unknown'), kg: formatDecimal(r.new_best_e1rm_kg ?? 0) })}
          </AppText>
        ))}
        <Button block label={t('records.close')} onPress={dismiss} />
      </View>
    </Sheet>
  );
}

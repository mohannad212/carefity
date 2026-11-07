// Swap an exercise (deferred from M5 S9; prd/06 §6, `POST /plans/active/swap-exercise`): pick an
// exercise from the plan, say why (equipment, pain, preference), and the engine picks a safe
// replacement for every remaining session. Pro only: a free account gets the Pro lock from the
// server's `403 PRO_REQUIRED`, with no purchase button until billing (M8).
import React, { useMemo, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type Schemas, keys, useActivePlan } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { api } from '@/api/client';
import { AppText, Button, Chips, Screen, StateView } from '@/components';
import { useTheme } from '@/theme';

type Reason = Schemas['SwapIn']['reason'];
const REASONS: readonly Reason[] = ['equipment', 'pain', 'preference'];

export function SwapScreen() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const plan = useActivePlan();
  const [picked, setPicked] = useState<string | null>(null);
  const [reason, setReason] = useState<Reason>('equipment');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ from: string; to: string } | null>(null);
  const [error, setError] = useState<'pro' | 'noSwap' | 'gone' | 'generic' | null>(null);

  // One row per exercise: the swap applies to every remaining session that has it.
  const exercises = useMemo(() => {
    const seen = new Map<string, { id: string; name: string }>();
    for (const s of plan.data?.sessions ?? []) {
      for (const e of s.exercises) if (!seen.has(e.exercise_id)) seen.set(e.exercise_id, { id: e.id, name: e.name });
    }
    return [...seen.values()];
  }, [plan.data]);

  const swap = async () => {
    const chosen = exercises.find((e) => e.id === picked);
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      const out = await api.request<Schemas['SwapOut']>('POST', '/v1/plans/active/swap-exercise', {
        body: { plan_exercise_id: chosen.id, reason },
      });
      setResult({ from: chosen.name, to: out.plan_exercise.name });
      setPicked(null);
      void queryClient.invalidateQueries({ queryKey: keys.activePlan });
    } catch (e) {
      const code = e instanceof ApiError ? e.code : null;
      setError(code === 'PRO_REQUIRED' ? 'pro' : code === 'PLAN_VALIDATION_FAILED' ? 'noSwap' : code === 'NOT_FOUND' ? 'gone' : 'generic');
    } finally {
      setBusy(false);
    }
  };

  let body: React.ReactNode;
  if (plan.isPending) body = <StateView state={{ kind: 'loading' }} />;
  else if (plan.isError) body = <StateView state={{ kind: 'error', error: plan.error, onRetry: () => void plan.refetch() }} />;
  else if (!plan.data) body = <StateView state={{ kind: 'empty', title: t('swap.noPlanTitle'), body: t('swap.noPlanBody') }} />;
  else if (error === 'pro') {
    body = (
      <View testID="swap-locked" style={{ gap: spacing.sm }}>
        <AppText variant="headline" accessibilityRole="header">{t('swap.lockedTitle')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('swap.lockedBody')}</AppText>
      </View>
    );
  } else {
    body = (
      <>
        {result ? (
          <AppText variant="body" color="success" accessibilityLiveRegion="polite">{t('swap.done', result)}</AppText>
        ) : null}
        <View accessibilityRole="radiogroup" accessibilityLabel={t('swap.pick')}>
          <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('swap.pick')}</AppText>
          {exercises.map((e) => <ExerciseRow key={e.id} name={e.name} selected={e.id === picked} onPress={() => setPicked(e.id)} />)}
        </View>
        <Chips label={t('swap.why')} value={reason} onChange={setReason}
               options={REASONS.map((value) => ({ value, label: t(`swap.reasons.${value}`) }))} />
        {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{t(`swap.error.${error}`)}</AppText> : null}
        <Button block label={t('swap.confirm')} busy={busy} disabled={!picked} onPress={() => void swap()} />
      </>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('swap.title')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('swap.body')}</AppText>
        {body}
      </ScrollView>
    </Screen>
  );
}

function ExerciseRow({ name, selected, onPress }: { name: string; selected: boolean; onPress: () => void }) {
  const { colors, spacing, minTouchTarget } = useTheme();
  return (
    <Pressable accessibilityRole="radio" accessibilityLabel={name} accessibilityState={{ checked: selected }} onPress={onPress}
               style={({ pressed }) => [styles.row, { minHeight: minTouchTarget, gap: spacing.md, paddingVertical: spacing.sm,
                                                      borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border,
                                                      opacity: pressed ? 0.7 : 1 }]}>
      <AppText variant="body" style={styles.flex}>{name}</AppText>
      <AppText variant="label" color="accent">{selected ? '●' : '○'}</AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
});

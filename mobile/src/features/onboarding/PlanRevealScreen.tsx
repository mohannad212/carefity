// The plan reveal (prd/08 §2-§3): the plan onboarding asked for, every week by title, and the
// daily targets. A Pro plan is personalised in the background, so its job is followed first.
// "Start my plan" activates it and opens the app. A plan that couldn't be built says why and
// still opens the app (Train offers to build one later). No trial offer yet: billing is M8.
import React, { useEffect, useState } from 'react';
import { ScrollView, View } from 'react-native';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { api } from '@/api/client';
import { type Plan, keys } from '@/api/endpoints';
import { AppText, Button, Screen, StateView } from '@/components';
import { waitForJob, wait } from '@/features/train/service';
import { formatInt } from '@/format/numbers';
import type { OnboardingScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { useOnboarding } from './chat';
import { onboardingApi } from './service';

/** How the reveal waits for a Pro plan's job; the tests shorten it. */
export const reveal = { sleep: wait };

export function PlanRevealScreen({ route }: OnboardingScreenProps<'PlanReveal'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const { planId, jobId } = route.params; // `problem` is logged by the server; one message covers every cause
  const plan = useQuery({
    queryKey: ['plan', planId],
    enabled: planId != null,
    retry: false,
    queryFn: async () => {
      if (jobId) await waitForJob(api, jobId, reveal.sleep, Date.now);
      return onboardingApi.plan(planId!);
    },
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  // `/me` first: once it says completed, ending `revealing` opens the app instead of the chat.
  const open = async () => {
    await queryClient.invalidateQueries({ queryKey: keys.me });
    useOnboarding.getState().reset();
  };

  const start = async (p: Plan) => {
    setBusy(true);
    setError(false);
    try {
      const active = await onboardingApi.activate(p.id);
      queryClient.setQueryData(keys.activePlan, active);
      void queryClient.invalidateQueries({ queryKey: ['day'] });
      await open();
    } catch {
      setError(true);
      setBusy(false);
    }
  };

  // Nothing to reveal: say why, and let the person in.
  useEffect(() => {
    if (planId == null) useOnboarding.getState().setRevealing(true);
  }, [planId]);

  let body: React.ReactNode;
  if (planId == null) {
    body = (
      <View style={{ gap: spacing.md }}>
        <AppText variant="body" testID="reveal-problem">{t('onboarding.reveal.noPlan')}</AppText>
        <Button block label={t('onboarding.reveal.openApp')} onPress={() => void open()} />
      </View>
    );
  } else if (plan.isPending) {
    body = (
      <View style={{ gap: spacing.md }}>
        <AppText variant="body" color="onSurfaceMuted" accessibilityLiveRegion="polite">{t('onboarding.reveal.building')}</AppText>
        <StateView state={{ kind: 'loading' }} />
      </View>
    );
  } else if (plan.isError) {
    body = (
      <View style={{ gap: spacing.md }}>
        <AppText variant="body">{t('onboarding.reveal.notReady')}</AppText>
        <Button block variant="secondary" label={t('state.retry')} onPress={() => void plan.refetch()} />
        <Button block variant="ghost" label={t('onboarding.reveal.openApp')} onPress={() => void open()} />
      </View>
    );
  } else {
    body = <Reveal plan={plan.data} busy={busy} error={error} onStart={() => void start(plan.data)} />;
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('onboarding.reveal.title')}</AppText>
        {body}
      </ScrollView>
    </Screen>
  );
}

function Reveal({ plan, busy, error, onStart }: { plan: Plan; busy: boolean; error: boolean; onStart: () => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const tg = plan.targets;
  const weeks = [...new Set(plan.sessions.map((s) => s.week_no))].sort((a, b) => a - b);
  return (
    <View style={{ gap: spacing.lg }}>
      <View style={{ gap: spacing.xs, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
        <AppText variant="headline">{plan.template.title}</AppText>
        <AppText variant="body" numeric>
          {t('train.targets', { kcal: formatInt(tg.kcal), protein: formatInt(tg.protein_g), carbs: formatInt(tg.carbs_g), fat: formatInt(tg.fat_g) })}
        </AppText>
      </View>
      {weeks.map((week) => (
        <View key={week} style={{ gap: spacing.xs }}>
          <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('train.week', { week })}</AppText>
          {plan.sessions.filter((s) => s.week_no === week).sort((a, b) => a.day_no - b.day_no).map((s) => (
            <AppText key={s.id} variant="body">
              {t('onboarding.reveal.session', { title: s.title, count: s.exercises.length })}
            </AppText>
          ))}
        </View>
      ))}
      {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{t('onboarding.saveError')}</AppText> : null}
      <Button block busy={busy} label={t('onboarding.reveal.start')} onPress={onStart} />
    </View>
  );
}

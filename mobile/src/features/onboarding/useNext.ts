// After the summary and after each form: the next screening the server still wants, or, when
// both are in, the last write and the plan reveal.
import { useState } from 'react';
import { StackActions, useNavigation, type NavigationProp } from '@react-navigation/native';
import { useQueryClient } from '@tanstack/react-query';

import type { OnboardingStackParamList } from '@/navigation/types';

import { useOnboarding } from './chat';
import { finish, onboardingApi, remaining } from './service';

export function useNext() {
  const navigation = useNavigation<NavigationProp<OnboardingStackParamList>>();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  // Pushed, never navigated to: going back to the form already on screen (a `409` after it)
  // must show it again, blank, not leave its result up.
  const toScreening = (instrument: 'parq_plus' | 'ed_screen') =>
    navigation.dispatch(StackActions.push('OnboardingScreening', { instrument }));

  const next = async (justDone?: string) => {
    const summary = useOnboarding.getState().summary;
    if (!summary) {
      navigation.navigate('OnboardingForm');
      return;
    }
    setBusy(true);
    setFailed(false);
    try {
      const status = await onboardingApi.status();
      const left = remaining([...status.screenings_done, ...(justDone ? [justDone] : [])]);
      if (left[0]) {
        toScreening(left[0]);
        return;
      }
      const out = await finish(queryClient, summary);
      if (out.kind === 'screening') {
        toScreening(out.instrument);
        return;
      }
      useOnboarding.getState().setRevealing(true);
      navigation.navigate('PlanReveal', {
        planId: out.result.plan_id ?? null,
        jobId: out.result.plan_job_id ?? null,
        problem: out.result.plan_problem ? String(out.result.plan_problem.code ?? 'unknown') : null,
      });
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return { next, busy, failed };
}

// The PAR-Q+ and eating-disorder forms (prd/05 §9, prd/08 §2): the questions exactly as the
// server sends them (`GET /screenings/{instrument}`; never paraphrased, so the reviewed wording
// replaces the drafts with no app change), yes or no to each, then the result's message and,
// when it's positive, where to find help. A form still in development says so.
import React, { useEffect, useState } from 'react';
import { Linking, ScrollView, View } from 'react-native';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { AppText, Button, Chips, Screen, StateView } from '@/components';
import type { OnboardingScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { type ScreeningResult, onboardingApi } from './service';
import { useNext } from './useNext';

type Answer = 'yes' | 'no';

export function ScreeningScreen({ route }: OnboardingScreenProps<'OnboardingScreening'>) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const { instrument } = route.params;
  const form = useQuery({ queryKey: ['screening', instrument], queryFn: () => onboardingApi.form(instrument), staleTime: Infinity });
  const { next, busy: moving, failed: moveFailed } = useNext();
  const [answers, setAnswers] = useState<Record<string, Answer>>({});
  const [unanswered, setUnanswered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [result, setResult] = useState<ScreeningResult | null>(null);

  // A new instrument on the same screen (the next form): start clean.
  useEffect(() => {
    setAnswers({});
    setResult(null);
    setUnanswered(false);
  }, [instrument]);

  if (form.isPending) return <Screen><StateView state={{ kind: 'loading' }} /></Screen>;
  if (form.isError) return <Screen><StateView state={{ kind: 'error', error: form.error, onRetry: () => void form.refetch() }} /></Screen>;
  const f = form.data;

  const submit = async () => {
    if (f.questions.some((q) => !answers[q.id!])) {
      setUnanswered(true);
      return;
    }
    setUnanswered(false);
    setBusy(true);
    setError(false);
    try {
      const out = await onboardingApi.screen(f, Object.fromEntries(f.questions.map((q) => [q.id!, answers[q.id!] === 'yes'])));
      setResult(out);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{f.title}</AppText>
        {f.dev_unreviewed ? (
          <View testID="screening-dev" style={{ padding: spacing.md, borderRadius: radii.md, backgroundColor: colors.surface }}>
            <AppText variant="caption" color="warning">{t('onboarding.devForm')}</AppText>
          </View>
        ) : null}
        {result ? (
          <View style={{ gap: spacing.md }} accessibilityLiveRegion="polite">
            <AppText variant="body">{result.message}</AppText>
            {result.resources_url ? (
              <Button variant="secondary" label={t('onboarding.findHelp')} onPress={() => void Linking.openURL(result.resources_url!)} />
            ) : null}
            {moveFailed ? <AppText variant="body" color="danger">{t('onboarding.saveError')}</AppText> : null}
            <Button block busy={moving} label={t('onboarding.continue')} onPress={() => void next(f.instrument)} />
          </View>
        ) : (
          <>
            <AppText variant="body" color="onSurfaceMuted">{f.intro}</AppText>
            {f.questions.map((q, i) => (
              <View key={q.id} testID={`question-${f.instrument}-${q.id}`} style={{ gap: spacing.sm }}>
                <AppText variant="body">{t('onboarding.question', { n: i + 1, text: q.text })}</AppText>
                <Chips label={q.text!} value={answers[q.id!] ?? ('' as Answer)}
                       options={[{ value: 'yes', label: t('onboarding.yes') }, { value: 'no', label: t('onboarding.no') }]}
                       onChange={(v) => setAnswers((a) => ({ ...a, [q.id!]: v }))} />
              </View>
            ))}
            <AppText variant="caption" color="onSurfaceMuted">{f.disclaimer}</AppText>
            {unanswered ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{t('onboarding.answerAll')}</AppText> : null}
            {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{t('onboarding.saveError')}</AppText> : null}
            <Button block busy={busy} label={t('onboarding.submitForm')} onPress={() => void submit()} />
          </>
        )}
      </ScrollView>
    </Screen>
  );
}

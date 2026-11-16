// The onboarding chat (prd/08 §2 "Goal chat", prd/05 §9): the coach says it's an AI, asks about
// goals, training, injuries and food, and the summary card above the chat fills in as it learns
// (`profile_draft`). "Skip to the form" is always there; "Review my summary" appears once nothing
// required is missing. Without a model, or after 30 messages, the chat points to the form.
import React, { useEffect } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { AppText, Button, Screen, TextField } from '@/components';
import type { OnboardingScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { retryOnboarding, sendOnboarding, useOnboarding } from './chat';
import { type Draft, onboardingApi } from './service';

export function OnboardingChatScreen({ navigation }: OnboardingScreenProps<'OnboardingChat'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const insets = useSafeAreaInsets(); // the keyboard view measures from the safe area, not the screen top
  const lines = useOnboarding((s) => s.lines);
  const pending = useOnboarding((s) => s.pending);
  const missing = useOnboarding((s) => s.missing);
  const stop = useOnboarding((s) => s.stop);

  // Resume: the draft so far (the chat may have started on another launch).
  useEffect(() => {
    if (useOnboarding.getState().missing != null) return;
    onboardingApi.status().then((s) => {
      if (useOnboarding.getState().missing == null) useOnboarding.getState().setDraft(s.draft as Draft, s.missing);
    }).catch(() => undefined);
  }, []);

  const toForm = () => navigation.navigate('OnboardingForm');
  const ready = missing != null && missing.length === 0;

  return (
    <Screen>
      <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={insets.top}>
        <View style={[styles.row, { paddingTop: spacing.md, gap: spacing.sm }]}>
          <View style={styles.flex}>
            <AppText variant="title" accessibilityRole="header">{t('onboarding.title')}</AppText>
            <AppText variant="caption" color="onSurfaceMuted">{t('onboarding.disclosure')}</AppText>
          </View>
          <Button variant="ghost" label={t('onboarding.skip')} onPress={toForm} />
        </View>
        <ScrollView style={styles.flex} contentContainerStyle={{ gap: spacing.md, paddingVertical: spacing.md }}
                    keyboardShouldPersistTaps="handled">
          <SummaryCard />
          {ready ? <Button block label={t('onboarding.review')} onPress={toForm} /> : null}
          <Bubble text={t('onboarding.greeting')} />
          {lines.map((l) => <Bubble key={l.id} mine={l.role === 'user'} text={l.content} />)}
          {pending ? (
            <>
              <Bubble mine text={pending.content} />
              {pending.reply ? <Bubble text={pending.reply} /> : null}
              {pending.statusLine ? <Muted text={pending.statusLine} />
                : pending.phase !== 'failed' && !pending.reply ? <Muted text={t('coach.thinking')} /> : null}
              {pending.phase === 'failed' ? (
                <View style={{ gap: spacing.xs, alignItems: 'flex-start' }}>
                  <AppText variant="caption" color="danger" accessibilityLiveRegion="polite">
                    {t(`coach.failed.${pending.failure ?? 'generic'}`)}
                  </AppText>
                  <AppText variant="caption" color="onSurfaceMuted">{t('onboarding.orForm')}</AppText>
                  <View style={[styles.row, { gap: spacing.sm }]}>
                    <Button variant="secondary" label={t('coach.retry')} onPress={() => void retryOnboarding()} />
                    <Button variant="ghost" label={t('onboarding.useForm')} onPress={toForm} />
                  </View>
                </View>
              ) : null}
            </>
          ) : null}
          {stop ? (
            <View style={{ gap: spacing.sm }} accessibilityLiveRegion="polite">
              <AppText variant="body">{t(`onboarding.stop.${stop}`)}</AppText>
              <Button label={t('onboarding.useForm')} onPress={toForm} />
            </View>
          ) : null}
        </ScrollView>
        {stop ? null : <Composer />}
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Composer() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const input = useOnboarding((s) => s.input);
  const setInput = useOnboarding((s) => s.setInput);
  const pending = useOnboarding((s) => s.pending);
  const busy = !!pending && pending.phase !== 'failed';
  return (
    <View style={[styles.row, { gap: spacing.sm, alignItems: 'flex-end', paddingBottom: spacing.sm }]}>
      <View style={styles.flex}>
        <TextField label={t('onboarding.inputLabel')} value={input} onChangeText={setInput} multiline maxLength={4000}
                   placeholder={t('coach.placeholder')} />
      </View>
      <Button label={t('coach.send')} disabled={busy || input.trim().length === 0} onPress={() => void sendOnboarding(input)} />
    </View>
  );
}

/** What the chat has learned, live; "Still to cover" names what's missing. */
export function SummaryCard() {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const draft = useOnboarding((s) => s.draft);
  const missing = useOnboarding((s) => s.missing);
  const rows = summaryRows(t, draft);
  return (
    <View testID="summary-card" accessibilityLabel={t('onboarding.summaryTitle')}
          style={{ gap: spacing.xs, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="label" accessibilityRole="header">{t('onboarding.summaryTitle')}</AppText>
      {rows.length === 0 ? <AppText variant="body" color="onSurfaceMuted">{t('onboarding.summaryEmpty')}</AppText> : null}
      {rows.map(([label, value]) => (
        <AppText key={label} variant="body">{t('onboarding.row', { label, value })}</AppText>
      ))}
      {missing && missing.length > 0 ? (
        <AppText variant="caption" color="onSurfaceMuted">
          {t('onboarding.stillToCover', { fields: missing.map((m) => t(`onboarding.fields.${m}`, { defaultValue: m })).join(', ') })}
        </AppText>
      ) : null}
    </View>
  );
}

function summaryRows(t: (k: string, o?: Record<string, unknown>) => string, d: Draft): [string, string][] {
  const rows: [string, string][] = [];
  const add = (field: string, value: string | null | undefined) => {
    if (value) rows.push([t(`onboarding.fields.${field}`), value]);
  };
  add('goal', d.goal ? t(`profileForm.goals.${d.goal}`) : null);
  add('experience', d.experience ? t(`profileForm.experiences.${d.experience}`) : null);
  add('training_days_per_week', d.training_days_per_week != null
    ? t('onboarding.daysValue', { count: d.training_days_per_week }) : null);
  add('session_minutes', d.session_minutes != null ? t('profileForm.minutesValue', { n: d.session_minutes }) : null);
  add('training_location', d.training_location ? t(`profileForm.locations.${d.training_location}`) : null);
  add('activity_level', d.activity_level ? t(`profileForm.activities.${d.activity_level}`) : null);
  add('current_weight_kg', d.current_weight_kg != null ? t('onboarding.kg', { value: d.current_weight_kg }) : null);
  add('injuries', d.injuries?.length ? d.injuries.map((i) => t(`onboarding.regions.${i.body_region}`)).join(', ') : null);
  add('food_exclusions', d.food_exclusions?.length ? d.food_exclusions.map((e) => e.item).join(', ') : null);
  return rows;
}

function Bubble({ text, mine = false }: { text: string; mine?: boolean }) {
  const { colors, radii, spacing } = useTheme();
  return (
    <View style={{ maxWidth: '85%', alignSelf: mine ? 'flex-end' : 'flex-start', padding: spacing.md, borderRadius: radii.md,
                   backgroundColor: mine ? colors.accent : colors.surface }}>
      <AppText variant="body" color={mine ? 'onAccent' : 'onSurface'} selectable>{text}</AppText>
    </View>
  );
}

function Muted({ text }: { text: string }) {
  return <AppText variant="caption" color="onSurfaceMuted" accessibilityLiveRegion="polite">{text}</AppText>;
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  row: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap' },
});

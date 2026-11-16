// Train (prd/08 §2-§3): the plan and the way into a session.
// - No training profile yet: an invitation to the profile form (the M6 chat replaces it).
// - A profile but no plan: "Build my plan" (`POST /plans/generate`, then activate).
// - A plan: the daily targets it set, the next session with Start (or Resume for a session in
//   progress on this phone), and every session by week, done ones ticked. All of it reads from
//   the cache, so it works offline once loaded.
import React, { useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type Plan, type PlanSession, useActivePlan, useExerciseProgress, useProfile } from '@/api/endpoints';
import { AppText, Button, IconButton, type Macro, Screen, SkeletonList } from '@/components';
import { formatDay, localDate } from '@/format/dates';
import { formatInt } from '@/format/numbers';
import type { TabScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { useActiveWorkout, useDoneSessions } from './hooks';
import { planErrorText, targetNoteText } from './messages';
import { buildPlan, nextSession } from './service';
import { useTrain } from './store';
import { useStartSession } from './useStart';

export function TrainScreen({ navigation }: TabScreenProps<'Train'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const profile = useProfile();
  const plan = useActivePlan();
  const active = useActiveWorkout();
  const done = useDoneSessions();
  const start = useStartSession();
  useExerciseProgress(); // "last time" for the session, read now in case the gym has no signal
  const today = localDate();

  // Only a pull shows the spinner (a background refetch on focus must not cover the plan).
  const [refreshing, setRefreshing] = useState(false);
  const refresh = () => {
    setRefreshing(true);
    void Promise.allSettled([profile.refetch(), plan.refetch()]).finally(() => setRefreshing(false));
  };

  let body: React.ReactNode;
  if ((profile.isPending || plan.isPending) && !profile.isError && !plan.isError) {
    body = <SkeletonList rows={4} />;
  } else if (profile.isError && profile.data === undefined) {
    body = <Notice text={t('train.loadError')} action={{ label: t('state.retry'), onPress: refresh }} />;
  } else if (profile.data == null) {
    body = (
      <Card title={t('train.setUpTitle')} body={t('train.setUpBody')}
            action={{ label: t('train.setUp'), onPress: () => navigation.navigate('TrainingProfile') }} />
    );
  } else if (plan.data == null) {
    body = plan.isError
      ? <Notice text={t('train.loadError')} action={{ label: t('state.retry'), onPress: refresh }} />
      : <BuildCard reason="onboarding" />;
  } else {
    const next = nextSession(plan.data, today, done.data);
    body = (
      <>
        <Rebuild />
        {active.data ? (
          <Button block label={t('train.resume')} onPress={() => navigation.navigate('Workout')} />
        ) : next ? (
          <Button block label={t('train.startNext', { title: next.title })} onPress={() => void start(next)} />
        ) : null}
        <Targets plan={plan.data} />
        <Button variant="secondary" label={t('train.swap')} onPress={() => navigation.navigate('SwapExercise')} />
        <Sessions plan={plan.data} done={done.data ?? new Set()} next={next?.id ?? null}
                  onStart={active.data ? undefined : (s) => void start(s)} />
      </>
    );
  }

  return (
    <Screen>
      <View style={[styles.header, { paddingTop: spacing.md, paddingBottom: spacing.sm }]}>
        <View style={styles.flex}>
          <AppText variant="title" accessibilityRole="header">{t('train.title')}</AppText>
          {plan.data ? <AppText variant="caption" color="onSurfaceMuted">{plan.data.template.title}</AppText> : null}
        </View>
        {profile.data ? (
          <IconButton icon="settings" label={t('train.editProfile')} onPress={() => navigation.navigate('TrainingProfile')} />
        ) : null}
      </View>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingBottom: spacing.xxl }}
                  refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
        {body}
      </ScrollView>
    </Screen>
  );
}

function BuildCard({ reason }: { reason: 'onboarding' | 'user_request' | 'goal_changed' }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const setRebuild = useTrain((s) => s.setRebuildSuggested);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rebuild = reason !== 'onboarding';
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await buildPlan(queryClient, reason);
      setRebuild(false);
    } catch (e) {
      setError(planErrorText(t, e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title={rebuild ? t('train.rebuildTitle') : t('train.buildTitle')}
          body={busy ? t('train.building') : rebuild ? t('train.rebuildBody') : t('train.buildBody')}
          action={{ label: rebuild ? t('train.rebuild') : t('train.build'), onPress: () => void run(), busy }} error={error} />
  );
}

function Rebuild() {
  const suggested = useTrain((s) => s.rebuildSuggested);
  return suggested ? <BuildCard reason="goal_changed" /> : null;
}

function Targets({ plan }: { plan: Plan }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const tg = plan.targets;
  return (
    <View style={{ gap: spacing.md, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('train.targetsTitle')}</AppText>
      <View accessible accessibilityLabel={t('train.targets', { kcal: formatInt(tg.kcal), protein: formatInt(tg.protein_g),
                                                                carbs: formatInt(tg.carbs_g), fat: formatInt(tg.fat_g) })}
            style={[styles.row, { gap: spacing.md }]}>
        <Stat value={formatInt(tg.kcal)} unit="kcal" />
        <Stat value={formatInt(tg.protein_g)} unit="g" macro="protein" />
        <Stat value={formatInt(tg.carbs_g)} unit="g" macro="carbs" />
        <Stat value={formatInt(tg.fat_g)} unit="g" macro="fat" />
      </View>
      {tg.realistic_target_date ? (
        <AppText variant="caption" color="onSurfaceMuted">{t('train.targetDate', { date: formatDay(tg.realistic_target_date) })}</AppText>
      ) : null}
      {tg.notes.map((code) => {
        const text = targetNoteText(t, code);
        return text ? <AppText key={code} variant="caption" color="onSurfaceMuted">{text}</AppText> : null;
      })}
    </View>
  );
}

/** One target: the number large, its name under it with the macro's colour key. */
function Stat({ value, unit, macro }: { value: string; unit: string; macro?: Macro }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  return (
    <View style={[styles.flex, { gap: 2 }]} importantForAccessibility="no-hide-descendants">
      <AppText variant="headline" numeric>{value}</AppText>
      <View style={[styles.row, { gap: spacing.xs }]}>
        {macro ? <View style={{ width: 6, height: 6, borderRadius: radii.pill, backgroundColor: colors[macro] }} /> : null}
        <AppText variant="caption" color="onSurfaceMuted">{macro ? `${t(`macro.${macro}`)} ${unit}` : unit}</AppText>
      </View>
    </View>
  );
}

function Sessions({ plan, done, next, onStart }: { plan: Plan; done: ReadonlySet<string>; next: string | null;
                                                   onStart?: (s: PlanSession) => void }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const weeks = [...new Set(plan.sessions.map((s) => s.week_no))].sort((a, b) => a - b);
  return (
    <View style={{ gap: spacing.lg }}>
      {weeks.map((week) => {
        const sessions = plan.sessions.filter((s) => s.week_no === week).sort((a, b) => a.day_no - b.day_no);
        const deload = sessions.some((s) => s.is_deload);
        return (
          <View key={week} style={{ gap: spacing.xs }}>
            <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">
              {deload ? `${t('train.week', { week })} · ${t('train.deload')}` : t('train.week', { week })}
            </AppText>
            {sessions.map((s) => (
              <SessionRow key={s.id} session={s} done={done.has(s.id)} next={s.id === next} onStart={onStart} />
            ))}
          </View>
        );
      })}
    </View>
  );
}

function SessionRow({ session, done, next, onStart }: { session: PlanSession; done: boolean; next: boolean;
                                                       onStart?: (s: PlanSession) => void }) {
  const { t } = useTranslation();
  const { colors, spacing, minTouchTarget } = useTheme();
  const when = session.scheduled_on ? formatDay(session.scheduled_on) : t('train.unscheduled');
  const count = t('today.session.exercises', { count: session.exercises.length });
  const status = done ? '✓' : next ? t('train.next') : '';
  return (
    <Pressable
      accessibilityRole={onStart ? 'button' : undefined}
      accessibilityLabel={[session.title, when, count, done ? t('train.doneA11y') : null].filter(Boolean).join(', ')}
      accessibilityHint={onStart ? t('train.startHint') : undefined}
      disabled={!onStart}
      onPress={() => onStart?.(session)}
      style={({ pressed }) => [styles.row, { minHeight: minTouchTarget, paddingVertical: spacing.sm, gap: spacing.md,
                                             borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border,
                                             opacity: pressed ? 0.7 : 1 }]}
    >
      <View style={styles.flex}>
        <AppText variant="body">{session.title}</AppText>
        <AppText variant="caption" color="onSurfaceMuted">{`${when} · ${count}`}</AppText>
      </View>
      {status ? <AppText variant="label" color={done ? 'success' : 'accent'}>{status}</AppText> : null}
    </Pressable>
  );
}

interface Action {
  label: string;
  onPress: () => void;
  busy?: boolean;
}

function Card({ title, body, action, error }: { title: string; body: string; action: Action; error?: string | null }) {
  const { colors, radii, spacing } = useTheme();
  return (
    <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="headline" accessibilityRole="header">{title}</AppText>
      <AppText variant="body" color="onSurfaceMuted">{body}</AppText>
      {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{error}</AppText> : null}
      <View style={{ marginTop: spacing.sm }}>
        <Button label={action.label} busy={action.busy} onPress={action.onPress} />
      </View>
    </View>
  );
}

function Notice({ text, action }: { text: string; action: Action }) {
  const { spacing } = useTheme();
  return (
    <View style={{ gap: spacing.sm }}>
      <AppText variant="body" color="onSurfaceMuted">{text}</AppText>
      <Button variant="secondary" label={action.label} onPress={action.onPress} />
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap' },
  flex: { flex: 1 },
  row: { flexDirection: 'row', alignItems: 'center' },
});

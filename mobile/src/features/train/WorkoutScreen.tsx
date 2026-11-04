// The session screen (prd/08 §4.3). The plan session's exercises with their prescription,
// suggested load and last time; one exercise at a time takes the set editor (reps, load and
// optional RIR on steppers). Logging a set saves it on the phone, queues the workout in the
// outbox and starts the rest timer. Finish sends `ended_at`; a record is celebrated when the
// server answers. Everything here works offline.
import React, { useEffect, useMemo, useReducer, useState, useSyncExternalStore } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { onlineManager, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type ExerciseProgress, type PlanExercise, type PlanSession, type WorkoutSetIn, useActivePlan,
  useExerciseProgress } from '@/api/endpoints';
import { AppText, Button, Screen, Sheet, SkeletonList, Stepper } from '@/components';
import { formatDecimal } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import type { ActiveWorkout } from '@/offline/workouts';
import { useTheme } from '@/theme';

import { useActiveWorkout } from './hooks';
import { discardWorkout, extendRest, finishWorkout, logSet, removeSet, restTimer, skipRest } from './service';

const LOAD_STEP = 2.5;

function useOnline(): boolean {
  return useSyncExternalStore((cb) => onlineManager.subscribe(cb), () => onlineManager.isOnline());
}

export function WorkoutScreen({ navigation }: AppScreenProps<'Workout'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const active = useActiveWorkout();
  const plan = useActivePlan();
  const progress = useExerciseProgress();
  const online = useOnline();
  const [confirm, setConfirm] = useState<'finish' | 'discard' | null>(null);
  const [busy, setBusy] = useState(false);
  const [focus, setFocus] = useState<string | null>(null);

  const workout = active.data ?? null;
  const session = useMemo<PlanSession | null>(
    () => plan.data?.sessions.find((s) => s.id === workout?.plan_session_id) ?? null,
    [plan.data, workout?.plan_session_id],
  );
  const exercises = useMemo(() => [...(session?.exercises ?? [])].sort((a, b) => a.position - b.position), [session]);
  const byExercise = useMemo(() => new Map((progress.data ?? []).map((p) => [p.exercise_id, p])), [progress.data]);

  // The exercise taking sets: the one tapped, else the first with sets still to do.
  const current = focus ?? exercises.find((e) => countFor(workout, e.exercise_id) < e.sets)?.id ?? exercises.at(-1)?.id ?? null;

  if (active.isPending) return <Screen><View style={{ paddingVertical: spacing.lg }}><SkeletonList rows={4} /></View></Screen>;
  if (!workout) {
    return (
      <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
        <AppText variant="headline">{t('workout.done')}</AppText>
        <Button label={t('sheet.close')} onPress={() => navigation.goBack()} />
      </Screen>
    );
  }

  const end = async (kind: 'finish' | 'discard') => {
    setBusy(true);
    try {
      if (kind === 'finish') await finishWorkout(queryClient);
      else await discardWorkout(queryClient);
      setConfirm(null);
      navigation.goBack();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg, paddingBottom: spacing.xxl * 3 }}
                  keyboardShouldPersistTaps="handled">
        <AppText variant="title" accessibilityRole="header">{session?.title ?? t('workout.free')}</AppText>
        {!online ? <AppText variant="caption" color="onSurfaceMuted">{t('workout.offline')}</AppText> : null}
        {exercises.length === 0 ? <AppText variant="body" color="onSurfaceMuted">{t('workout.empty')}</AppText> : null}
        {exercises.map((e) => (
          <ExerciseBlock key={e.id} exercise={e} workout={workout} progress={byExercise.get(e.exercise_id) ?? null}
                         open={e.id === current} onOpen={() => setFocus(e.id)} />
        ))}
        <View style={{ gap: spacing.sm, marginTop: spacing.lg }}>
          <Button block label={t('workout.finish')} onPress={() => setConfirm('finish')} />
          <Button block variant="ghost" label={t('workout.discard')} onPress={() => setConfirm('discard')} />
        </View>
      </ScrollView>

      <RestBar workout={workout} />

      <Sheet visible={confirm === 'finish'} title={t('workout.finishTitle')} onClose={() => setConfirm(null)}>
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('workout.finishBody', { count: workout.sets.length })}</AppText>
          <Button block busy={busy} label={t('workout.finishConfirm')} onPress={() => void end('finish')} />
          <Button block variant="ghost" label={t('workout.keepGoing')} onPress={() => setConfirm(null)} />
        </View>
      </Sheet>
      <Sheet visible={confirm === 'discard'} title={t('workout.discardTitle')} onClose={() => setConfirm(null)}>
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('workout.discardBody')}</AppText>
          <Button block busy={busy} label={t('workout.discardConfirm')} onPress={() => void end('discard')} />
          <Button block variant="ghost" label={t('workout.keepGoing')} onPress={() => setConfirm(null)} />
        </View>
      </Sheet>
    </Screen>
  );
}

function countFor(workout: ActiveWorkout | null, exerciseId: string): number {
  return workout?.sets.filter((s) => s.exercise_id === exerciseId && !s.is_warmup).length ?? 0;
}

function ExerciseBlock({ exercise, workout, progress, open, onOpen }: {
  exercise: PlanExercise; workout: ActiveWorkout; progress: ExerciseProgress | null; open: boolean; onOpen: () => void;
}) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const sets = workout.sets.filter((s) => s.exercise_id === exercise.exercise_id);
  const prescription = exercise.rep_min === exercise.rep_max
    ? t('train.setsFixed', { sets: exercise.sets, min: exercise.rep_min })
    : t('train.sets', { sets: exercise.sets, min: exercise.rep_min, max: exercise.rep_max });
  const lastTime = progress?.last_top_reps != null
    ? progress.last_top_load_kg != null
      ? t('workout.lastTime', { reps: progress.last_top_reps, load: formatDecimal(progress.last_top_load_kg) })
      : t('workout.lastTimeReps', { reps: progress.last_top_reps })
    : null;
  return (
    <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} onPress={onOpen} style={{ gap: spacing.xs }}>
        <AppText variant="headline" accessibilityRole="header">{exercise.name}</AppText>
        <AppText variant="body" color="onSurfaceMuted">
          {[prescription, exercise.load_kg_suggested != null ? t('workout.suggested', { load: formatDecimal(exercise.load_kg_suggested) }) : null]
            .filter(Boolean).join(' · ')}
        </AppText>
        {lastTime ? <AppText variant="caption" color="onSurfaceMuted">{lastTime}</AppText> : null}
        {exercise.notes.map((n) => <AppText key={n} variant="caption" color="onSurfaceMuted">{n}</AppText>)}
      </Pressable>
      {sets.map((s) => <LoggedSet key={s.id} set={s} />)}
      {open ? <SetEditor exercise={exercise} logged={sets} progress={progress} /> : null}
    </View>
  );
}

function LoggedSet({ set }: { set: WorkoutSetIn }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const main = set.load_kg != null
    ? t('workout.setDoneLoad', { n: set.set_no, reps: set.reps, load: formatDecimal(set.load_kg) })
    : t('workout.setDone', { n: set.set_no, reps: set.reps });
  return (
    <View style={[styles.row, { gap: spacing.sm }]}>
      <View style={styles.flex}>
        <AppText variant="body" numeric>{main}</AppText>
        {set.rir != null ? <AppText variant="caption" color="onSurfaceMuted">{t('workout.setRir', { rir: set.rir })}</AppText> : null}
      </View>
      <Button variant="ghost" label={t('workout.removeSet', { n: set.set_no })} onPress={() => void removeSet(queryClient, set.id)} />
    </View>
  );
}

function SetEditor({ exercise, logged, progress }: { exercise: PlanExercise; logged: WorkoutSetIn[]; progress: ExerciseProgress | null }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const last = logged.at(-1);
  const [reps, setReps] = useState<number>(last?.reps ?? exercise.rep_min);
  const [load, setLoad] = useState<number | null>(
    last ? (last.load_kg ?? null) : exercise.load_kg_suggested ?? progress?.last_top_load_kg ?? null,
  );
  const [rir, setRir] = useState<number | null>(last?.rir ?? null);
  const [busy, setBusy] = useState(false);
  const n = logged.length + 1;
  const extra = logged.length >= exercise.sets;
  const log = async () => {
    setBusy(true);
    try {
      await logSet(queryClient, { exercise_id: exercise.exercise_id, reps, load_kg: load, rir }, exercise.rest_seconds);
    } finally {
      setBusy(false);
    }
  };
  return (
    <View style={{ gap: spacing.md, marginTop: spacing.sm }}>
      {extra ? <AppText variant="label" color="success">{t('workout.allSetsDone')}</AppText> : null}
      <View style={[styles.wrap, { gap: spacing.lg }]}>
        <Stepper label={t('workout.reps')} value={reps} onChange={(v) => setReps(v ?? 0)} step={1} min={0} max={200} />
        <Stepper label={t('workout.load')} value={load} onChange={setLoad} step={LOAD_STEP} min={0} max={600}
                 format={formatDecimal} emptyText={t('workout.noLoad')} start={LOAD_STEP * 2} />
        <Stepper label={t('workout.rir')} value={rir} onChange={setRir} step={1} min={0} max={10}
                 emptyText={t('workout.rirEmpty')} start={exercise.target_rir ?? 2} />
      </View>
      <Button block variant={extra ? 'secondary' : 'primary'} busy={busy}
              label={extra ? t('workout.extraSet') : t('workout.logSet', { n })} onPress={() => void log()} />
    </View>
  );
}

const pad = (n: number) => String(n).padStart(2, '0');
const clockText = (seconds: number) => `${Math.floor(seconds / 60)}:${pad(seconds % 60)}`;

/** The rest timer along the bottom: time left, +15 s, Skip. Redraws every second. */
function RestBar({ workout }: { workout: ActiveWorkout }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const queryClient = useQueryClient();
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const timer = restTimer(workout);
  const left = timer.remaining();
  useEffect(() => {
    if (left == null) return;
    const id = setInterval(() => {
      timer.tick();
      redraw();
    }, 1000);
    return () => clearInterval(id);
  }, [left == null, timer]); // eslint-disable-line react-hooks/exhaustive-deps -- restart only when a rest starts or stops
  if (left == null) return null;
  return (
    <View
      style={[styles.bar, { gap: spacing.sm, padding: spacing.lg, backgroundColor: colors.surfaceRaised, borderColor: colors.border }]}
    >
      <View style={styles.flex} accessible accessibilityLiveRegion="polite"
            accessibilityLabel={left > 0 ? t('train.rest.a11y', { seconds: left }) : t('train.rest.done')}>
        <AppText variant="caption" color="onSurfaceMuted">{t('train.rest.title')}</AppText>
        <AppText variant="headline" numeric>{left > 0 ? t('train.rest.left', { time: clockText(left) }) : t('train.rest.done')}</AppText>
      </View>
      {left > 0 ? <Button variant="secondary" label={t('train.rest.extend')} onPress={() => void extendRest(queryClient)} /> : null}
      <Button variant="ghost" label={left > 0 ? t('train.rest.skip') : t('sheet.close')} onPress={() => void skipRest(queryClient)} />
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  wrap: { flexDirection: 'row', flexWrap: 'wrap' },
  flex: { flex: 1 },
  bar: { position: 'absolute', left: 0, right: 0, bottom: 0, flexDirection: 'row', alignItems: 'center',
         borderTopWidth: StyleSheet.hairlineWidth },
});

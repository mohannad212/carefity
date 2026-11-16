// The session screen (prd/08 §4.3), laid out like a gym log: a header with the time, volume and
// sets so far; one card per exercise with a set table (SET · PREVIOUS · KG · REPS · ✓). Ticking a
// row logs that set (an empty box takes the greyed value shown in it) and starts the exercise's
// rest timer; unticking removes it. Each exercise's ⋯ menu replaces it (for today, or in the plan
// from now on), changes its rest timer or removes it; "+ Add set" and "Add exercise" grow the
// session. Today's changes never touch the plan unless asked. Everything here works offline.
import React, { useEffect, useMemo, useReducer, useState, useSyncExternalStore } from 'react';
import { Pressable, ScrollView, StyleSheet, TextInput, View } from 'react-native';
import { onlineManager, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type WorkoutSetIn, useActivePlan, useExerciseHistory, useExerciseProgress } from '@/api/endpoints';
import { AppText, Button, Chips, Icon, IconButton, Screen, Sheet, SkeletonList } from '@/components';
import { localDate } from '@/format/dates';
import { formatDecimal, formatInt } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import type { ActiveWorkout, SessionExercise } from '@/offline/workouts';
import { useTheme } from '@/theme';

import { useActiveWorkout } from './hooks';
import {
  REST_CHOICES, addSetRow, discardWorkout, editSet, extendRest, finishWorkout, logSet, previousSets, removeExercise,
  removeSet, removeSetRow, restTimer, setExerciseRest, skipRest, workoutExercises,
} from './service';

function useOnline(): boolean {
  return useSyncExternalStore((cb) => onlineManager.subscribe(cb), () => onlineManager.isOnline());
}

/** Redraw every second while mounted (the header clock). */
function useTick() {
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    const id = setInterval(redraw, 1000);
    return () => clearInterval(id);
  }, []);
}

const pad = (n: number) => String(n).padStart(2, '0');
const clockText = (seconds: number) => `${Math.floor(seconds / 60)}:${pad(seconds % 60)}`;
const durationText = (seconds: number) => {
  const h = Math.floor(seconds / 3600);
  return h > 0 ? `${h}:${pad(Math.floor((seconds % 3600) / 60))}:${pad(seconds % 60)}` : clockText(seconds);
};
/** "82,5" or "82.5" → 82.5; empty or nonsense → null. */
const parseNumber = (text: string) => {
  const n = Number(text.replace(',', '.').trim());
  return text.trim() === '' || !Number.isFinite(n) ? null : n;
};

export function WorkoutScreen({ navigation }: AppScreenProps<'Workout'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const active = useActiveWorkout();
  const plan = useActivePlan();
  const online = useOnline();
  const [confirm, setConfirm] = useState<'finish' | 'discard' | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const workout = active.data ?? null;
  const title = plan.data?.sessions.find((s) => s.id === workout?.plan_session_id)?.title ?? t('workout.free');
  const exercises = useMemo(() => workoutExercises(workout, plan.data), [workout, plan.data]);
  const menuExercise = exercises.find((e) => e.key === menu) ?? null;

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
      <Header title={title} workout={workout} onFinish={() => setConfirm('finish')} />
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.md, paddingBottom: spacing.xxl * 3 }}
                  keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag">
        {!online ? <AppText variant="caption" color="onSurfaceMuted">{t('workout.offline')}</AppText> : null}
        {exercises.length === 0 ? <AppText variant="body" color="onSurfaceMuted">{t('workout.empty')}</AppText> : null}
        {exercises.map((e) => (
          <ExerciseCard key={e.key} exercise={e} workout={workout} onMenu={() => setMenu(e.key)} />
        ))}
        <Button block variant="secondary" icon="plus" label={t('workout.addExercise')}
                onPress={() => navigation.navigate('ExercisePicker', { mode: 'add' })} />
        <Button block variant="ghost" tone="danger" label={t('workout.discard')} onPress={() => setConfirm('discard')} />
      </ScrollView>

      <RestBar workout={workout} />

      <Sheet visible={menuExercise != null} title={menuExercise?.name ?? ''} onClose={() => setMenu(null)}>
        {menuExercise ? (
          <ExerciseMenu exercise={menuExercise} done={doneSets(workout, menuExercise.exercise_id).length}
                        onClose={() => setMenu(null)}
                        onReplace={(scope) => {
                          setMenu(null);
                          navigation.navigate('ExercisePicker', scope === 'today'
                            ? { mode: 'replace', key: menuExercise.key, currentId: menuExercise.exercise_id }
                            : { mode: 'plan', planExerciseId: menuExercise.plan_exercise_id ?? undefined,
                                currentId: menuExercise.exercise_id });
                        }} />
        ) : null}
      </Sheet>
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
          <Button block busy={busy} tone="danger" variant="secondary" label={t('workout.discardConfirm')} onPress={() => void end('discard')} />
          <Button block variant="ghost" label={t('workout.keepGoing')} onPress={() => setConfirm(null)} />
        </View>
      </Sheet>
    </Screen>
  );
}

function doneSets(workout: ActiveWorkout, exerciseId: string): WorkoutSetIn[] {
  return workout.sets.filter((s) => s.exercise_id === exerciseId && !s.is_warmup);
}

/** Title, Finish, and the running totals: time since the start, volume (kg × reps) and sets. */
function Header({ title, workout, onFinish }: { title: string; workout: ActiveWorkout; onFinish: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  useTick();
  const seconds = Math.max(0, Math.floor((Date.now() - Date.parse(workout.started_at)) / 1000));
  const volume = workout.sets.reduce((sum, s) => sum + (s.load_kg ?? 0) * s.reps, 0);
  const stats: [string, string][] = [
    [t('workout.stat.duration'), durationText(seconds)],
    [t('workout.stat.volume'), t('workout.kg', { value: formatInt(volume) })],
    [t('workout.stat.sets'), formatInt(workout.sets.length)],
  ];
  return (
    <View style={{ gap: spacing.md, paddingTop: spacing.sm, paddingBottom: spacing.md, borderBottomWidth: StyleSheet.hairlineWidth,
                   borderColor: colors.border }}>
      <View style={[styles.row, { gap: spacing.md }]}>
        <AppText variant="title" accessibilityRole="header" style={styles.flex} numberOfLines={2}>{title}</AppText>
        <Button label={t('workout.finish')} onPress={onFinish} />
      </View>
      <View style={[styles.row, { gap: spacing.xl }]}>
        {stats.map(([label, value]) => (
          <View key={label} accessible accessibilityLabel={`${label}: ${value}`}>
            <AppText variant="caption" color="onSurfaceMuted">{label}</AppText>
            <AppText variant="headline" numeric color={label === stats[0]![0] ? 'accent' : 'onSurface'}>{value}</AppText>
          </View>
        ))}
      </View>
    </View>
  );
}

const COLS = { set: 36, prev: 1.3, kg: 1, reps: 1, check: 44 } as const;

function ExerciseCard({ exercise, workout, onMenu }: { exercise: SessionExercise; workout: ActiveWorkout; onMenu: () => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const queryClient = useQueryClient();
  const plan = useActivePlan();
  const progress = useExerciseProgress();
  const history = useExerciseHistory(exercise.exercise_id);
  const [drafts, setDrafts] = useState<Record<number, { kg?: string; reps?: string }>>({});

  const done = doneSets(workout, exercise.exercise_id);
  const previous = previousSets(history.data, localDate());
  const last = progress.data?.find((p) => p.exercise_id === exercise.exercise_id);
  const rows = Math.max(exercise.sets, done.length);
  const reps = exercise.rep_min === exercise.rep_max
    ? t('workout.repsFixed', { n: exercise.rep_min })
    : t('workout.repsRange', { min: exercise.rep_min, max: exercise.rep_max });
  const rest = exercise.rest_seconds ? t('workout.restEvery', { time: clockText(exercise.rest_seconds) }) : t('workout.restOff');

  /** What an empty row would log: last session's set, else this session's last set, else the plan. */
  const fallback = (i: number) => {
    const prev = previous[i] ?? previous.at(-1);
    const before = done.at(-1);
    return {
      kg: prev?.load_kg ?? before?.load_kg ?? exercise.load_kg_suggested ?? (last?.last_top_load_kg ?? null),
      reps: prev?.reps ?? before?.reps ?? exercise.rep_min,
    };
  };

  const complete = async (i: number) => {
    const d = drafts[i] ?? {};
    const f = fallback(i);
    const kg = d.kg != null && d.kg !== '' ? parseNumber(d.kg) : f.kg;
    const r = d.reps != null && d.reps !== '' ? parseNumber(d.reps) : f.reps;
    await logSet(queryClient, { exercise_id: exercise.exercise_id, reps: Math.max(0, Math.round(r ?? 0)),
                                load_kg: kg == null ? null : Math.min(Math.max(kg, 0), 600), rir: null }, exercise.rest_seconds);
    setDrafts((all) => {
      const next = { ...all };
      delete next[i];
      return next;
    });
  };

  return (
    <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.lg, backgroundColor: colors.surface }}>
      <View style={[styles.row, { gap: spacing.sm }]}>
        <View style={styles.flex}>
          <AppText variant="headline" color="accent" accessibilityRole="header">{exercise.name}</AppText>
          <AppText variant="caption" color="onSurfaceMuted">{`${reps} · ${rest}`}</AppText>
        </View>
        <IconButton icon="more" label={t('workout.menu', { name: exercise.name })} onPress={onMenu} />
      </View>
      {exercise.notes.map((n) => <AppText key={n} variant="caption" color="onSurfaceMuted">{n}</AppText>)}

      <View style={[styles.row, { gap: spacing.sm, marginTop: spacing.xs }]} importantForAccessibility="no-hide-descendants"
            accessibilityElementsHidden>
        <AppText variant="caption" color="onSurfaceMuted" style={{ width: COLS.set, textAlign: 'center' }}>{t('workout.col.set')}</AppText>
        <AppText variant="caption" color="onSurfaceMuted" style={{ flex: COLS.prev }}>{t('workout.col.previous')}</AppText>
        <AppText variant="caption" color="onSurfaceMuted" style={{ flex: COLS.kg, textAlign: 'center' }}>{t('workout.col.kg')}</AppText>
        <AppText variant="caption" color="onSurfaceMuted" style={{ flex: COLS.reps, textAlign: 'center' }}>{t('workout.col.reps')}</AppText>
        <View style={{ width: COLS.check, alignItems: 'center' }}><Icon name="check" size={16} color="onSurfaceMuted" /></View>
      </View>

      {Array.from({ length: rows }, (_, i) => {
        const set = done[i];
        const prev = previous[i];
        const prevText = prev ? (prev.load_kg != null ? t('workout.prev', { kg: formatDecimal(prev.load_kg), reps: prev.reps })
                                                       : t('workout.prevReps', { reps: prev.reps })) : '–';
        const f = fallback(i);
        return (
          <SetRow key={set?.id ?? `row-${i}`} name={exercise.name} n={i + 1} prev={prevText} set={set ?? null}
                  draft={drafts[i] ?? {}} placeholder={{ kg: f.kg == null ? '–' : formatDecimal(f.kg), reps: String(f.reps) }}
                  onDraft={(d) => setDrafts((all) => ({ ...all, [i]: { ...all[i], ...d } }))}
                  onEdit={(change) => set && void editSet(queryClient, set.id, change)}
                  onToggle={() => (set ? void removeSet(queryClient, set.id) : void complete(i))} />
        );
      })}

      <View style={[styles.row, { gap: spacing.sm }]}>
        <View style={styles.flex}>
          <Button block variant="secondary" icon="plus" label={t('workout.addSet')}
                  onPress={() => void addSetRow(queryClient, plan.data, exercise.key)} />
        </View>
        {rows > Math.max(done.length, 1) ? (
          <Button variant="ghost" label={t('workout.removeRow')}
                  onPress={() => void removeSetRow(queryClient, plan.data, exercise.key, done.length)} />
        ) : null}
      </View>
    </View>
  );
}

function SetRow({ name, n, prev, set, draft, placeholder, onDraft, onEdit, onToggle }: {
  name: string; n: number; prev: string; set: WorkoutSetIn | null; draft: { kg?: string; reps?: string };
  placeholder: { kg: string; reps: string };
  onDraft: (d: { kg?: string; reps?: string }) => void;
  onEdit: (change: Partial<Pick<WorkoutSetIn, 'reps' | 'load_kg'>>) => void;
  onToggle: () => void;
}) {
  const { t } = useTranslation();
  const { colors, radii, spacing, type, minTouchTarget, maxFontScale } = useTheme();
  const isDone = set != null;
  const [kgText, setKgText] = useState<string | null>(null);
  const [repsText, setRepsText] = useState<string | null>(null);
  const kgValue = isDone ? (kgText ?? (set.load_kg == null ? '' : formatDecimal(set.load_kg))) : draft.kg ?? '';
  const repsValue = isDone ? (repsText ?? String(set.reps)) : draft.reps ?? '';
  const input = (value: string, label: string, ph: string, decimal: boolean, onChange: (v: string) => void, onDone: () => void) => (
    <TextInput
      value={value} onChangeText={onChange} onEndEditing={onDone} placeholder={ph} accessibilityLabel={label}
      keyboardType={decimal ? 'decimal-pad' : 'number-pad'} selectTextOnFocus maxLength={6}
      placeholderTextColor={colors.onSurfaceMuted} maxFontSizeMultiplier={maxFontScale}
      style={[type.body, styles.cell, { fontFamily: type.label.fontFamily, color: colors.onSurface, minHeight: minTouchTarget - 8,
               borderRadius: radii.sm, backgroundColor: isDone ? 'transparent' : colors.surfaceRaised }]}
    />
  );
  return (
    <View style={[styles.row, { gap: spacing.sm, minHeight: minTouchTarget, borderRadius: radii.sm,
                                backgroundColor: isDone ? colors.accentSoft : 'transparent' }]}
          testID={`set-row-${n}`}>
      <AppText variant="label" numeric style={{ width: COLS.set, textAlign: 'center' }}>{String(n)}</AppText>
      <AppText variant="caption" color="onSurfaceMuted" numeric style={{ flex: COLS.prev }} numberOfLines={1}
               accessibilityLabel={t('workout.prevA11y', { name, n, prev })}>{prev}</AppText>
      <View style={{ flex: COLS.kg }}>
        {input(kgValue, t('workout.kgA11y', { name, n }), placeholder.kg, true,
               (v) => (isDone ? setKgText(v) : onDraft({ kg: v })),
               () => {
                 if (!isDone || kgText == null) return;
                 const kg = parseNumber(kgText);
                 onEdit({ load_kg: kg == null ? null : Math.min(Math.max(kg, 0), 600) });
                 setKgText(null);
               })}
      </View>
      <View style={{ flex: COLS.reps }}>
        {input(repsValue, t('workout.repsA11y', { name, n }), placeholder.reps, false,
               (v) => (isDone ? setRepsText(v) : onDraft({ reps: v })),
               () => {
                 if (!isDone || repsText == null) return;
                 const r = parseNumber(repsText);
                 if (r != null) onEdit({ reps: Math.min(Math.max(Math.round(r), 0), 200) });
                 setRepsText(null);
               })}
      </View>
      <Pressable
        accessibilityRole="checkbox" accessibilityState={{ checked: isDone }}
        accessibilityLabel={isDone ? t('workout.undoSet', { name, n }) : t('workout.completeSet', { name, n })}
        onPress={onToggle} hitSlop={4}
        style={({ pressed }) => [styles.check, { width: COLS.check, height: minTouchTarget, borderRadius: radii.sm,
                                                 backgroundColor: isDone ? colors.success : colors.surfaceRaised,
                                                 opacity: pressed ? 0.7 : 1 }]}
      >
        <Icon name="check" size={20} color={isDone ? 'onAccent' : 'onSurfaceMuted'} strokeWidth={2.6} />
      </Pressable>
    </View>
  );
}

function ExerciseMenu({ exercise, done, onClose, onReplace }: {
  exercise: SessionExercise; done: number; onClose: () => void; onReplace: (scope: 'today' | 'plan') => void;
}) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const plan = useActivePlan();
  const [removing, setRemoving] = useState(false);
  const restValue = exercise.rest_seconds == null ? 'off' : String(exercise.rest_seconds);
  return (
    <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
      <Button block variant="secondary" label={t('workout.replaceToday')} onPress={() => onReplace('today')} />
      {exercise.plan_exercise_id ? (
        <Button block variant="secondary" label={t('workout.replacePlan')} onPress={() => onReplace('plan')} />
      ) : null}
      <Chips label={t('workout.restTimer')} value={restValue}
             onChange={(v) => void setExerciseRest(queryClient, plan.data, exercise.key, v === 'off' ? null : Number(v))}
             options={REST_CHOICES.map((s) => ({ value: s == null ? 'off' : String(s),
                                                 label: s == null ? t('workout.restOffShort') : clockText(s) }))} />
      {removing ? (
        <View style={{ gap: spacing.sm }}>
          <AppText variant="body">{done > 0 ? t('workout.removeBodySets', { count: done }) : t('workout.removeBody')}</AppText>
          <Button block variant="secondary" tone="danger" label={t('workout.removeConfirm')}
                  onPress={() => { onClose(); void removeExercise(queryClient, plan.data, exercise.key); }} />
        </View>
      ) : (
        <Button block variant="ghost" tone="danger" label={t('workout.removeExercise')} onPress={() => setRemoving(true)} />
      )}
    </View>
  );
}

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
  flex: { flex: 1 },
  cell: { textAlign: 'center', paddingHorizontal: 4, paddingVertical: 6 },
  check: { alignItems: 'center', justifyContent: 'center' },
  bar: { position: 'absolute', left: 0, right: 0, bottom: 0, flexDirection: 'row', alignItems: 'center',
         borderTopWidth: StyleSheet.hairlineWidth },
});

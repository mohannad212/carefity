// The session screen (prd/08 §4.3), laid out like a gym log: a header with the time, volume and
// sets so far, and the rest countdown pinned under it while a rest runs (so the keyboard never
// hides it); one card per exercise with a set table (SET · PREVIOUS · KG · REPS · ✓).
//
// - Ticking a row logs that set (an empty box takes the greyed value shown in it) and starts the
//   exercise's rest; unticking removes it. A done row's numbers can be changed in place: the
//   change is saved as you type, so the volume follows.
// - Tapping the SET cell picks the set's type: warm-up (W), normal, drop set (D), failure (F).
// - Exercises can be paired into a superset: done back to back, with the rest after the last
//   one of the round. A coloured bar and "Superset 1" mark the pair.
// - Each exercise's ⋯ menu replaces it (for today, or in the plan from now on), makes or breaks a
//   superset, changes its rest timer or removes it; "+ Add set" and "Add exercise" grow the
//   session. Today's changes never touch the plan unless asked. Everything works offline.
import React, { useEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore } from 'react';
import { Pressable, ScrollView, StyleSheet, TextInput, View } from 'react-native';
import { onlineManager, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type WorkoutSetIn, useActivePlan, useExerciseHistory, useExerciseLibrary, useExerciseProgress } from '@/api/endpoints';
import { AppText, Button, Chips, Icon, IconButton, Screen, Sheet, SkeletonList } from '@/components';
import { localDate } from '@/format/dates';
import { formatDecimal, formatInt } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import type { ActiveWorkout, SessionExercise } from '@/offline/workouts';
import { type SemanticColors, useTheme } from '@/theme';

import { ExerciseDemo, ExerciseThumb } from './ExerciseDemo';
import { useActiveWorkout } from './hooks';
import {
  REST_CHOICES, type SetType, addSetRow, discardWorkout, editSet, endsRound, extendRest, finishWorkout, leaveSuperset,
  logSet, previousSets, removeExercise, removeSet, removeSetRow, restTimer, setExerciseRest, skipRest, supersetWith,
  workoutExercises,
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
const clampLoad = (kg: number) => Math.min(Math.max(kg, 0), 600);
const clampReps = (r: number) => Math.min(Math.max(Math.round(r), 0), 200);

const SET_TYPES: readonly SetType[] = ['warmup', 'normal', 'drop', 'failure'];
/** The letter in the SET cell, and its colour; a normal set shows its number instead. */
const TYPE_MARK: Record<Exclude<SetType, 'normal'>, { letter: string; color: keyof SemanticColors }> = {
  warmup: { letter: 'W', color: 'warning' },
  drop: { letter: 'D', color: 'protein' },
  failure: { letter: 'F', color: 'danger' },
};
/** One colour per superset, in turn. */
const SUPERSET_COLORS: readonly (keyof SemanticColors)[] = ['accent', 'protein', 'carbs', 'fat'];

export function WorkoutScreen({ navigation }: AppScreenProps<'Workout'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const active = useActiveWorkout();
  const plan = useActivePlan();
  const online = useOnline();
  const [confirm, setConfirm] = useState<'finish' | 'discard' | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const [howTo, setHowTo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const library = useExerciseLibrary();
  const libraryById = useMemo(() => new Map((library.data ?? []).map((e) => [e.id, e])), [library.data]);

  const workout = active.data ?? null;
  const title = plan.data?.sessions.find((s) => s.id === workout?.plan_session_id)?.title ?? t('workout.free');
  const exercises = useMemo(() => workoutExercises(workout, plan.data), [workout, plan.data]);
  const menuExercise = exercises.find((e) => e.key === menu) ?? null;
  const howToExercise = exercises.find((e) => e.key === howTo) ?? null;
  const howToInfo = howToExercise ? libraryById.get(howToExercise.exercise_id) ?? null : null;
  // Supersets are numbered in the order they appear: "Superset 1", "Superset 2".
  const supersetNo = useMemo(() => {
    const order = [...new Set(exercises.map((e) => e.superset).filter((g): g is number => g != null))];
    return new Map(order.map((g, i) => [g, i]));
  }, [exercises]);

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
      <RestPanel workout={workout} />
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.md, paddingBottom: spacing.xxl * 2 }}
                  keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag"
                  automaticallyAdjustKeyboardInsets>
        {!online ? <AppText variant="caption" color="onSurfaceMuted">{t('workout.offline')}</AppText> : null}
        {exercises.length === 0 ? <AppText variant="body" color="onSurfaceMuted">{t('workout.empty')}</AppText> : null}
        {exercises.map((e) => {
          const no = e.superset != null ? supersetNo.get(e.superset) ?? null : null;
          return (
            <ExerciseCard key={e.key} exercise={e} workout={workout} supersetNo={no}
                          mediaKey={libraryById.get(e.exercise_id)?.media_key ?? null}
                          endsRound={endsRound(exercises, e.key)} onMenu={() => setMenu(e.key)}
                          onHowTo={() => setHowTo(e.key)} />
          );
        })}
        <Button block variant="secondary" icon="plus" label={t('workout.addExercise')}
                onPress={() => navigation.navigate('ExercisePicker', { mode: 'add' })} />
        <Button block variant="ghost" tone="danger" label={t('workout.discard')} onPress={() => setConfirm('discard')} />
      </ScrollView>

      <Sheet visible={howToExercise != null} title={howToExercise?.name ?? ''} onClose={() => setHowTo(null)}>
        <View style={{ gap: spacing.md }}>
          <ExerciseDemo mediaKey={howToInfo?.media_key} name={howToExercise?.name ?? ''} />
          {howToInfo
            ? howToInfo.instructions.map((step, i) => (
              <View key={step} style={[styles.row, { gap: spacing.sm, alignItems: 'flex-start' }]}>
                <AppText variant="label" color="accent">{`${i + 1}.`}</AppText>
                <AppText variant="body" style={styles.flex}>{step}</AppText>
              </View>
            ))
            : <AppText variant="body" color="onSurfaceMuted">{t('workout.howToOffline')}</AppText>}
        </View>
      </Sheet>
      <Sheet visible={menuExercise != null} title={menuExercise?.name ?? ''} onClose={() => setMenu(null)}>
        {menuExercise ? (
          <ExerciseMenu exercise={menuExercise} others={exercises.filter((e) => e.key !== menuExercise.key)}
                        done={doneSets(workout, menuExercise.exercise_id).length}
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

/** An exercise's sets in the order done (warm-ups included: they have rows too). */
function doneSets(workout: ActiveWorkout, exerciseId: string): WorkoutSetIn[] {
  return workout.sets.filter((s) => s.exercise_id === exerciseId);
}

const typeOf = (s: WorkoutSetIn): SetType => s.set_type ?? (s.is_warmup ? 'warmup' : 'normal');

/** Title, Finish, and the running totals: time since the start, volume (kg × reps, warm-ups left out) and sets. */
function Header({ title, workout, onFinish }: { title: string; workout: ActiveWorkout; onFinish: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  useTick();
  const seconds = Math.max(0, Math.floor((Date.now() - Date.parse(workout.started_at)) / 1000));
  const volume = workout.sets.reduce((sum, s) => sum + (typeOf(s) === 'warmup' ? 0 : (s.load_kg ?? 0) * s.reps), 0);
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

/**
 * The rest between sets, pinned under the header while it runs: the time left in large type, a
 * bar emptying towards the next set, −15 s / +15 s / Skip. At zero it says the rest is over (and
 * the phone buzzes) instead of a notification banner.
 */
function RestPanel({ workout }: { workout: ActiveWorkout }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const queryClient = useQueryClient();
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const timer = restTimer(workout);
  const left = timer.remaining();
  const running = left != null && left > 0;
  useEffect(() => {
    if (!running) return;
    // Redraw once a second while it counts; once it's over nothing changes, so nothing redraws.
    const id = setInterval(() => {
      timer.tick();
      redraw();
    }, 1000);
    return () => clearInterval(id);
  }, [running, timer]);
  if (left == null) return null;
  const total = workout.rest?.seconds ?? timer.current?.seconds ?? left;
  const fraction = total > 0 ? Math.min(left / total, 1) : 0;
  if (left === 0) {
    // Over: a slim strip in the accent until the next set is ticked or it's closed.
    return (
      <View testID="rest-panel" style={[styles.row, { gap: spacing.sm, marginTop: spacing.md, paddingLeft: spacing.lg,
                                                      paddingRight: spacing.xs, borderRadius: radii.lg, backgroundColor: colors.accent }]}>
        <View style={styles.flex} accessible accessibilityLiveRegion="polite" accessibilityLabel={t('train.rest.done')}>
          <AppText variant="headline" color="onAccent">{t('workout.restOverTitle')}</AppText>
          <AppText variant="caption" color="onAccent">{t('workout.restOverHint')}</AppText>
        </View>
        <Pressable accessibilityRole="button" accessibilityLabel={t('sheet.close')} onPress={() => void skipRest(queryClient)}
                   style={({ pressed }) => [styles.check, { width: 52, height: 56, opacity: pressed ? 0.6 : 1 }]}>
          <Icon name="close" size={22} color="onAccent" />
        </Pressable>
      </View>
    );
  }
  return (
    <View testID="rest-panel"
          style={{ gap: spacing.sm, marginTop: spacing.md, padding: spacing.md, borderRadius: radii.lg, backgroundColor: colors.accentSoft }}>
      <View style={[styles.row, { gap: spacing.md }]}>
        <View style={styles.flex} accessible accessibilityLiveRegion="polite" accessibilityLabel={t('train.rest.a11y', { seconds: left })}>
          <AppText variant="caption" color="onSurfaceMuted">{t('train.rest.title')}</AppText>
          <AppText variant="display" numeric color="accent">{clockText(left)}</AppText>
        </View>
        <Button variant="secondary" label={t('workout.restLess')} onPress={() => void extendRest(queryClient, -15)} />
        <Button variant="secondary" label={t('train.rest.extend')} onPress={() => void extendRest(queryClient)} />
      </View>
      <View style={{ height: 6, borderRadius: radii.pill, backgroundColor: colors.track, overflow: 'hidden' }}
            importantForAccessibility="no-hide-descendants">
        <View style={{ width: `${fraction * 100}%`, height: 6, borderRadius: radii.pill, backgroundColor: colors.accent }} />
      </View>
      <Button block variant="ghost" label={t('train.rest.skip')} onPress={() => void skipRest(queryClient)} />
    </View>
  );
}

const COLS = { set: 44, prev: 1.2, kg: 1, reps: 1, check: 44 } as const;

function ExerciseCard({ exercise, workout, supersetNo, mediaKey, endsRound: last, onMenu, onHowTo }: {
  exercise: SessionExercise; workout: ActiveWorkout; supersetNo: number | null; mediaKey: string | null; endsRound: boolean;
  onMenu: () => void; onHowTo: () => void;
}) {
  const { t } = useTranslation();
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const queryClient = useQueryClient();
  const plan = useActivePlan();
  const progress = useExerciseProgress();
  const history = useExerciseHistory(exercise.exercise_id);
  const [drafts, setDrafts] = useState<Record<number, { kg?: string; reps?: string; type?: SetType }>>({});
  const [typing, setTyping] = useState<number | null>(null);

  const done = doneSets(workout, exercise.exercise_id);
  const previous = previousSets(history.data, localDate());
  const last5 = progress.data?.find((p) => p.exercise_id === exercise.exercise_id);
  const rows = Math.max(exercise.sets, done.length);
  const reps = exercise.rep_min === exercise.rep_max
    ? t('workout.repsFixed', { n: exercise.rep_min })
    : t('workout.repsRange', { min: exercise.rep_min, max: exercise.rep_max });
  const rest = !last ? t('workout.restAfterRound')
    : exercise.rest_seconds ? t('workout.restEvery', { time: clockText(exercise.rest_seconds) }) : t('workout.restOff');
  const ssColor = supersetNo != null ? SUPERSET_COLORS[supersetNo % SUPERSET_COLORS.length]! : null;

  /** What an empty row would log: last session's set, else this session's last set, else the plan. */
  const fallback = (i: number) => {
    const prev = previous[i] ?? previous.at(-1);
    const before = done.at(-1);
    return {
      kg: prev?.load_kg ?? before?.load_kg ?? exercise.load_kg_suggested ?? (last5?.last_top_load_kg ?? null),
      reps: prev?.reps ?? before?.reps ?? exercise.rep_min,
    };
  };

  const complete = async (i: number) => {
    const d = drafts[i] ?? {};
    const f = fallback(i);
    const kg = d.kg != null && d.kg !== '' ? parseNumber(d.kg) : f.kg;
    const r = d.reps != null && d.reps !== '' ? parseNumber(d.reps) : f.reps;
    // In a superset the rest comes after the round's last exercise; a set before it starts none.
    await logSet(queryClient, { exercise_id: exercise.exercise_id, reps: clampReps(r ?? 0), load_kg: kg == null ? null : clampLoad(kg),
                                rir: null, set_type: d.type ?? 'normal' }, last ? exercise.rest_seconds : null);
    setDrafts((all) => {
      const next = { ...all };
      delete next[i];
      return next;
    });
  };

  // Working sets are numbered 1, 2, 3…; warm-ups, drop and failure sets show a letter instead.
  let working = 0;
  const marks = Array.from({ length: rows }, (_, i) => {
    const type = done[i] ? typeOf(done[i]!) : drafts[i]?.type ?? 'normal';
    if (type === 'normal') {
      working += 1;
      return { type, text: String(working) };
    }
    return { type, text: TYPE_MARK[type].letter };
  });

  return (
    <View style={[styles.row, { alignItems: 'stretch', borderRadius: radii.lg, backgroundColor: colors.surface, overflow: 'hidden' }]}>
      {ssColor ? <View style={{ width: 4, backgroundColor: colors[ssColor] }} /> : null}
      <View style={[styles.flex, { gap: spacing.sm, padding: spacing.lg }]}>
        {ssColor ? (
          <AppText variant="caption" color={ssColor}>{t('workout.supersetLabel', { n: (supersetNo ?? 0) + 1 })}</AppText>
        ) : null}
        <View style={[styles.row, { gap: spacing.sm }]}>
          <Pressable accessibilityRole="button" accessibilityLabel={t('workout.howTo', { name: exercise.name })} onPress={onHowTo}
                     style={({ pressed }) => [styles.row, styles.flex, { gap: spacing.md, minHeight: minTouchTarget,
                                                         opacity: pressed ? 0.6 : 1 }]}>
            <ExerciseThumb mediaKey={mediaKey} size={48} />
            <View style={styles.flex}>
              <AppText variant="headline" color="accent" accessibilityRole="header">{exercise.name}</AppText>
              <AppText variant="caption" color="onSurfaceMuted">{`${reps} · ${rest}`}</AppText>
            </View>
          </Pressable>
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
            <SetRow key={set?.id ?? `row-${i}`} name={exercise.name} n={i + 1} mark={marks[i]!} prev={prevText} set={set ?? null}
                    draft={drafts[i] ?? {}} placeholder={{ kg: f.kg == null ? '–' : formatDecimal(f.kg), reps: String(f.reps) }}
                    onDraft={(d) => setDrafts((all) => ({ ...all, [i]: { ...all[i], ...d } }))}
                    onEdit={(change) => set && void editSet(queryClient, set.id, change)}
                    onType={() => setTyping(i)}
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

      <Sheet visible={typing != null} title={t('workout.setTypeTitle', { n: (typing ?? 0) + 1 })} onClose={() => setTyping(null)}>
        <View style={{ gap: spacing.sm, paddingBottom: spacing.lg }}>
          {SET_TYPES.map((type) => {
            const current = typing != null ? marks[typing]?.type : null;
            return (
              <Pressable key={type} accessibilityRole="radio" accessibilityState={{ checked: current === type }}
                         accessibilityLabel={t(`workout.setType.${type}`)}
                         onPress={() => {
                           const i = typing!;
                           setTyping(null);
                           const set = done[i];
                           if (set) void editSet(queryClient, set.id, { set_type: type });
                           else setDrafts((all) => ({ ...all, [i]: { ...all[i], type } }));
                         }}
                         style={({ pressed }) => [styles.row, { gap: spacing.md, minHeight: 52, paddingHorizontal: spacing.md,
                                                                borderRadius: radii.md, opacity: pressed ? 0.7 : 1,
                                                                backgroundColor: current === type ? colors.accentSoft : colors.surfaceRaised }]}>
                <View style={[styles.mark, { borderRadius: radii.sm, backgroundColor: colors.surface }]}>
                  <AppText variant="label" color={type === 'normal' ? 'onSurface' : TYPE_MARK[type].color}>
                    {type === 'normal' ? '1' : TYPE_MARK[type].letter}
                  </AppText>
                </View>
                <View style={styles.flex}>
                  <AppText variant="body">{t(`workout.setType.${type}`)}</AppText>
                  <AppText variant="caption" color="onSurfaceMuted">{t(`workout.setTypeHint.${type}`)}</AppText>
                </View>
                {current === type ? <Icon name="check" size={18} color="accent" /> : null}
              </Pressable>
            );
          })}
        </View>
      </Sheet>
    </View>
  );
}

/** Saves a done set's changed number as you type, a moment after the last key. */
function useLiveEdit(onEdit: (value: string) => void) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<string | null>(null);
  const flush = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    if (pending.current != null) onEdit(pending.current);
    pending.current = null;
  };
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  return {
    change(value: string) {
      pending.current = value;
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(flush, 350);
    },
    flush,
  };
}

function SetRow({ name, n, mark, prev, set, draft, placeholder, onDraft, onEdit, onType, onToggle }: {
  name: string; n: number; mark: { type: SetType; text: string }; prev: string; set: WorkoutSetIn | null;
  draft: { kg?: string; reps?: string };
  placeholder: { kg: string; reps: string };
  onDraft: (d: { kg?: string; reps?: string }) => void;
  onEdit: (change: Partial<Pick<WorkoutSetIn, 'reps' | 'load_kg'>>) => void;
  onType: () => void;
  onToggle: () => void;
}) {
  const { t } = useTranslation();
  const { colors, radii, spacing, type, minTouchTarget, maxFontScale } = useTheme();
  const isDone = set != null;
  const [kgText, setKgText] = useState<string | null>(null);
  const [repsText, setRepsText] = useState<string | null>(null);
  const kgLive = useLiveEdit((v) => {
    const kg = parseNumber(v);
    onEdit({ load_kg: kg == null ? null : clampLoad(kg) });
  });
  const repsLive = useLiveEdit((v) => {
    const r = parseNumber(v);
    if (r != null) onEdit({ reps: clampReps(r) });
  });
  const kgValue = isDone ? (kgText ?? (set.load_kg == null ? '' : formatDecimal(set.load_kg))) : draft.kg ?? '';
  const repsValue = isDone ? (repsText ?? String(set.reps)) : draft.reps ?? '';
  const input = (value: string, label: string, ph: string, decimal: boolean, onChange: (v: string) => void, onDone: () => void) => (
    <TextInput
      value={value} onChangeText={onChange} onEndEditing={onDone} onBlur={onDone} placeholder={ph} accessibilityLabel={label}
      keyboardType={decimal ? 'decimal-pad' : 'number-pad'} selectTextOnFocus maxLength={6}
      placeholderTextColor={colors.onSurfaceMuted} maxFontSizeMultiplier={maxFontScale}
      style={[type.body, styles.cell, { fontFamily: type.label.fontFamily, color: colors.onSurface, minHeight: minTouchTarget - 8,
               borderRadius: radii.sm, backgroundColor: isDone ? 'transparent' : colors.surfaceRaised }]}
    />
  );
  const markColor = mark.type === 'normal' ? 'onSurface' : TYPE_MARK[mark.type].color;
  return (
    <View style={[styles.row, { gap: spacing.sm, minHeight: minTouchTarget, borderRadius: radii.sm,
                                backgroundColor: isDone ? colors.accentSoft : 'transparent' }]}
          testID={`set-row-${n}`}>
      <Pressable accessibilityRole="button" accessibilityLabel={t('workout.setTypeA11y', { name, n, type: t(`workout.setType.${mark.type}`) })}
                 onPress={onType} hitSlop={4}
                 style={({ pressed }) => [styles.check, { width: COLS.set, minHeight: minTouchTarget, opacity: pressed ? 0.6 : 1 }]}>
        <AppText variant="label" numeric color={markColor}>{mark.text}</AppText>
      </Pressable>
      <AppText variant="caption" color="onSurfaceMuted" numeric style={{ flex: COLS.prev }} numberOfLines={1}
               accessibilityLabel={t('workout.prevA11y', { name, n, prev })}>{prev}</AppText>
      <View style={{ flex: COLS.kg }}>
        {input(kgValue, t('workout.kgA11y', { name, n }), placeholder.kg, true,
               (v) => {
                 if (!isDone) return onDraft({ kg: v });
                 setKgText(v);
                 kgLive.change(v);
               },
               () => {
                 if (!isDone || kgText == null) return;
                 kgLive.flush();
                 setKgText(null);
               })}
      </View>
      <View style={{ flex: COLS.reps }}>
        {input(repsValue, t('workout.repsA11y', { name, n }), placeholder.reps, false,
               (v) => {
                 if (!isDone) return onDraft({ reps: v });
                 setRepsText(v);
                 repsLive.change(v);
               },
               () => {
                 if (!isDone || repsText == null) return;
                 repsLive.flush();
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

function ExerciseMenu({ exercise, others, done, onClose, onReplace }: {
  exercise: SessionExercise; others: SessionExercise[]; done: number; onClose: () => void;
  onReplace: (scope: 'today' | 'plan') => void;
}) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const plan = useActivePlan();
  const [removing, setRemoving] = useState(false);
  const [pairing, setPairing] = useState(false);
  const restValue = exercise.rest_seconds == null ? 'off' : String(exercise.rest_seconds);
  const candidates = others.filter((o) => exercise.superset == null || o.superset !== exercise.superset);
  if (pairing) {
    return (
      <View style={{ gap: spacing.sm, paddingBottom: spacing.lg }}>
        <AppText variant="body" color="onSurfaceMuted">{t('workout.supersetPick')}</AppText>
        {candidates.map((o) => (
          <Button key={o.key} block variant="secondary" label={o.name}
                  onPress={() => { onClose(); void supersetWith(queryClient, plan.data, exercise.key, o.key); }} />
        ))}
        <Button block variant="ghost" label={t('workout.keepGoing')} onPress={() => setPairing(false)} />
      </View>
    );
  }
  return (
    <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
      <Button block variant="secondary" label={t('workout.replaceToday')} onPress={() => onReplace('today')} />
      {exercise.plan_exercise_id ? (
        <Button block variant="secondary" label={t('workout.replacePlan')} onPress={() => onReplace('plan')} />
      ) : null}
      {candidates.length > 0 ? (
        <Button block variant="secondary" label={t('workout.supersetAdd')} onPress={() => setPairing(true)} />
      ) : null}
      {exercise.superset != null ? (
        <Button block variant="secondary" label={t('workout.supersetLeave')}
                onPress={() => { onClose(); void leaveSuperset(queryClient, plan.data, exercise.key); }} />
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

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
  cell: { textAlign: 'center', paddingHorizontal: 4, paddingVertical: 6 },
  check: { alignItems: 'center', justifyContent: 'center' },
  mark: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
});

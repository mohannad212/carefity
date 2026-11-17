// Pick an exercise from the library (`GET /v1/exercises`): to add one to the session, to replace
// one for today, or (Pro) to replace one in the plan from today on. A search box and a muscle
// filter; when replacing, exercises with the same movement pattern come first ("Similar"), so
// the swap keeps the session's balance. Works offline once the library has been read.
// Injuries follow the plan engine's rule (`injuryFit`): an exercise that loads a moderate or
// severe injury is hidden (the header says how many), one that loads a mild injury shows a
// caution under its name.
import React, { useMemo, useState } from 'react';
import { FlatList, Pressable, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type LibraryExercise, useActivePlan, useExerciseLibrary, useInjuries } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { AppText, Icon, Screen, StateView, TextField } from '@/components';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { localDate } from '@/format/dates';

import { ExerciseThumb } from './ExerciseDemo';
import { activeInjuries, injuryFit } from './injuryFit';
import { addExercise, replaceExercise, replaceInPlan } from './service';

const ALL = 'all';

/** "upper_back" → "Upper back". */
const pretty = (s: string) => (s.charAt(0).toUpperCase() + s.slice(1)).replace(/_/g, ' ');

export function ExercisePickerScreen({ navigation, route }: AppScreenProps<'ExercisePicker'>) {
  const { mode, key, planExerciseId, currentId } = route.params;
  const { t } = useTranslation();
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const queryClient = useQueryClient();
  const library = useExerciseLibrary();
  const plan = useActivePlan();
  const injuries = useInjuries();
  const [query, setQuery] = useState('');
  const [muscle, setMuscle] = useState<string>(ALL);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const current = library.data?.find((e) => e.id === currentId) ?? null;
  const active = useMemo(() => activeInjuries(injuries.data, localDate()), [injuries.data]);
  const fits = useMemo(() => new Map((library.data ?? []).map((e) => [e.id, injuryFit(e, active)])),
                       [library.data, active]);
  const muscles = useMemo(() => [...new Set((library.data ?? []).map((e) => e.primary_muscle))].sort(), [library.data]);
  const list = useMemo(() => {
    const q = query.trim().toLowerCase();
    const safe = (library.data ?? []).filter((e) => !fits.get(e.id)?.blocked.length);
    const matches = safe.filter((e) => e.id !== currentId
      && (muscle === ALL || e.primary_muscle === muscle)
      && (q === '' || e.name.toLowerCase().includes(q) || e.primary_muscle.replace(/_/g, ' ').includes(q)
          || e.equipment.some((x) => x.includes(q))));
    const similar = current ? matches.filter((e) => e.pattern === current.pattern) : [];
    const rest = matches.filter((e) => !similar.includes(e)).sort((a, b) => a.name.localeCompare(b.name));
    return { similar, rest, hidden: (library.data?.length ?? 0) - safe.length };
  }, [library.data, query, muscle, current, currentId, fits]);

  const pick = async (exercise: LibraryExercise) => {
    setBusy(exercise.id);
    setError(null);
    try {
      if (mode === 'add') await addExercise(queryClient, plan.data, exercise);
      else if (mode === 'replace' && key) await replaceExercise(queryClient, plan.data, key, exercise);
      else if (mode === 'plan' && planExerciseId) await replaceInPlan(queryClient, planExerciseId, exercise.id);
      navigation.goBack();
    } catch (e) {
      const code = e instanceof ApiError ? e.code : null;
      setError(t(code === 'PRO_REQUIRED' ? 'picker.error.pro' : code === 'PLAN_VALIDATION_FAILED' ? 'picker.error.unsafe'
        : code == null ? 'picker.error.offline' : 'picker.error.generic'));
    } finally {
      setBusy(null);
    }
  };

  const row = ({ item }: { item: LibraryExercise }) => {
    const mild = fits.get(item.id)?.mild ?? [];
    const caution = mild.length
      ? t('picker.mildInjury', { regions: mild.map((r) => t(`onboarding.regions.${r}`)).join(', ').toLowerCase() }) : null;
    return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={item.name}
      accessibilityHint={[pretty(item.primary_muscle), item.equipment.map(pretty).join(', '), caution].filter(Boolean).join(' · ')}
      accessibilityState={{ busy: busy === item.id, disabled: busy != null }}
      disabled={busy != null}
      onPress={() => void pick(item)}
      style={({ pressed }) => [styles.row, { minHeight: minTouchTarget + 12, gap: spacing.md, paddingVertical: spacing.sm,
                                             borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border,
                                             opacity: pressed || busy === item.id ? 0.6 : 1 }]}
    >
      <ExerciseThumb mediaKey={item.media_key} size={44} fallback={
        <View style={[styles.badge, { borderRadius: radii.md, backgroundColor: colors.surfaceRaised }]}>
          <AppText variant="label" color="accent">{item.name.charAt(0)}</AppText>
        </View>
      } />
      <View style={styles.flex}>
        <AppText variant="body">{item.name}</AppText>
        <AppText variant="caption" color="onSurfaceMuted" numberOfLines={1}>
          {[pretty(item.primary_muscle), item.equipment.length ? item.equipment.map(pretty).join(', ') : t('picker.bodyweight')]
            .join(' · ')}
        </AppText>
        {caution ? <AppText variant="caption" color="warning" numberOfLines={1}>{caution}</AppText> : null}
      </View>
      <Icon name="chevron" size={18} color="onSurfaceMuted" />
    </Pressable>
    );
  };

  const header = (
    <View style={{ gap: spacing.md, paddingTop: spacing.sm, paddingBottom: spacing.sm }}>
      <AppText variant="title" accessibilityRole="header">{t(`picker.title.${mode}`)}</AppText>
      {mode === 'plan' ? <AppText variant="body" color="onSurfaceMuted">{t('picker.planBody')}</AppText> : null}
      <TextField label={t('picker.search')} labelHidden placeholder={t('picker.search')} value={query} onChangeText={setQuery}
                 autoCorrect={false} returnKeyType="search" clearButtonMode="while-editing" />
      <FlatList horizontal data={[ALL, ...muscles]} keyExtractor={(m) => m} showsHorizontalScrollIndicator={false}
                contentContainerStyle={{ gap: spacing.sm }} keyboardShouldPersistTaps="handled"
                renderItem={({ item: m }) => {
                  const on = m === muscle;
                  return (
                    <Pressable accessibilityRole="radio" accessibilityState={{ checked: on }}
                               accessibilityLabel={m === ALL ? t('picker.allMuscles') : pretty(m)} onPress={() => setMuscle(m)}
                               style={[styles.chip, { minHeight: minTouchTarget, borderRadius: radii.pill, paddingHorizontal: spacing.md,
                                                      backgroundColor: on ? colors.accent : colors.surface,
                                                      borderColor: on ? colors.accent : colors.border }]}>
                      <AppText variant="label" color={on ? 'onAccent' : 'onSurface'}>{m === ALL ? t('picker.allMuscles') : pretty(m)}</AppText>
                    </Pressable>
                  );
                }} />
      {list.hidden ? <AppText variant="caption" color="onSurfaceMuted">{t('picker.hiddenForInjury', { count: list.hidden })}</AppText> : null}
      {error ? <AppText variant="body" color="danger" accessibilityRole="alert">{error}</AppText> : null}
    </View>
  );

  if (library.isPending) return <Screen><StateView state={{ kind: 'loading' }} /></Screen>;
  if (library.isError && !library.data) {
    return <Screen><StateView state={{ kind: 'error', error: library.error, onRetry: () => void library.refetch() }} /></Screen>;
  }
  const data: (LibraryExercise | 'divider')[] = list.similar.length && list.rest.length
    ? [...list.similar, 'divider', ...list.rest] : [...list.similar, ...list.rest];
  return (
    <Screen>
      {/* The title, search and filters stay put; only the list scrolls. */}
      {header}
      <FlatList
        data={data}
        keyExtractor={(item) => (item === 'divider' ? 'divider' : item.id)}
        ListHeaderComponent={list.similar.length
          ? <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('picker.similar')}</AppText> : undefined}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        contentContainerStyle={{ paddingBottom: spacing.xxl }}
        ListEmptyComponent={<AppText variant="body" color="onSurfaceMuted">{t('picker.none')}</AppText>}
        renderItem={({ item }) => (item === 'divider'
          ? <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header" style={{ marginTop: spacing.lg }}>{t('picker.allExercises')}</AppText>
          : row({ item }))}
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
  badge: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  chip: { justifyContent: 'center', borderWidth: StyleSheet.hairlineWidth * 2 },
});

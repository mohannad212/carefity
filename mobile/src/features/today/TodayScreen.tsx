// Today (prd/08 §3): the calorie ring, the macros and today's meals, plus meal photos waiting
// for a connection or for confirmation. Changes saved on this phone show at once, before the
// server has them (`merge.ts`), marked "Not synced yet" until it does. A meal opens the meal
// editor. The header leads to History and Settings. Today's planned workout (or the one in
// progress) has a card with Start or Resume; the ring's targets are the active plan's. The
// coach card arrives with M6.
import React, { useMemo, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { useActivePlan, useDay, useExerciseProgress } from '@/api/endpoints';
import { AppText, Button, CalorieRing, IconButton, MacroBar, Screen, SkeletonList } from '@/components';
import { MEAL_TYPES, type MealType } from '@/features/log/draft';
import { canRetry, photoProblem } from '@/features/log/photoProblem';
import { usePendingMeals, usePhotos } from '@/features/log/hooks';
import { discardPhoto, retryPhoto } from '@/features/log/service';
import { useLog } from '@/features/log/store';
import { useActiveWorkout, useDoneSessions } from '@/features/train/hooks';
import { sessionOn } from '@/features/train/service';
import { useStartSession } from '@/features/train/useStart';
import { formatDay, localDate } from '@/format/dates';
import { formatInt } from '@/format/numbers';
import type { QueuedPhoto } from '@/offline/photos';
import type { TabScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { type DayRow, mergeDay } from './merge';

export function TodayScreen({ navigation }: TabScreenProps<'Today'>) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const date = localDate();
  // Only a pull shows the spinner: a background refetch (on focus, after a save) must not drop
  // the iOS refresh control over the content.
  const [pulling, setPulling] = useState(false);
  const pull = async () => {
    setPulling(true);
    try { await day.refetch(); } finally { setPulling(false); }
  };
  const day = useDay(date);
  const pending = usePendingMeals(date);
  const photos = usePhotos();
  const openLog = useLog((s) => s.setSheetOpen);
  const view = useMemo(() => mergeDay(day.data, pending.data ?? []), [day.data, pending.data]);

  const loading = day.isPending && !day.isError && view.rows.length === 0;
  const queued = photos.data ?? [];

  return (
    <Screen>
      <View style={[styles.header, { paddingTop: spacing.md, paddingBottom: spacing.sm }]}>
        <View style={styles.flex}>
          <AppText variant="title" accessibilityRole="header">{t('today.title')}</AppText>
          <AppText variant="caption" color="onSurfaceMuted">{formatDay(date)}</AppText>
        </View>
        <View style={[styles.row, { gap: spacing.sm }]}>
          <IconButton icon="history" label={t('today.history')} onPress={() => navigation.navigate('History')} />
          <IconButton icon="settings" label={t('settings.title')} onPress={() => navigation.navigate('Settings')} />
        </View>
      </View>
      <ScrollView
        contentContainerStyle={{ gap: spacing.xl, paddingBottom: spacing.xxl }}
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={() => void pull()} />}
      >
        {day.isError && !day.data ? (
          <View style={{ gap: spacing.sm }}>
            <AppText variant="body" color="onSurfaceMuted">{t('today.loadError')}</AppText>
            <Button variant="secondary" label={t('state.retry')} onPress={() => void day.refetch()} />
          </View>
        ) : null}

        <SessionCard date={date} onResume={() => navigation.navigate('Workout')} />

        {queued.map((p) => (
          <PhotoCard key={p.photo_id} photo={p} onReview={() => navigation.navigate('Review', { draftId: p.photo_id, photoId: p.photo_id })} />
        ))}

        {loading ? (
          <SkeletonList rows={3} />
        ) : (
          <>
            <View style={{ gap: spacing.xl, padding: spacing.lg, borderRadius: radii.lg, backgroundColor: colors.surface }}>
            <View style={{ alignItems: 'center', gap: spacing.sm }}>
              {view.targets?.kcal ? (
                <CalorieRing eaten={view.kcal} target={view.targets.kcal} />
              ) : (
                <>
                  <AppText variant="display" numeric>{t('today.eaten', { kcal: formatInt(view.kcal) })}</AppText>
                  <AppText variant="caption" color="onSurfaceMuted">{t('today.noTarget')}</AppText>
                </>
              )}
            </View>
            <View style={{ gap: spacing.md }}>
              <MacroBar macro="protein" grams={view.protein} target={view.targets?.protein_g ?? null} />
              <MacroBar macro="carbs" grams={view.carbs} target={view.targets?.carbs_g ?? null} />
              <MacroBar macro="fat" grams={view.fat} target={view.targets?.fat_g ?? null} />
            </View>
            </View>
            {view.rows.length === 0 ? (
              <View style={{ gap: spacing.sm }}>
                <AppText variant="headline" accessibilityRole="header">{t('today.emptyTitle')}</AppText>
                <AppText variant="body" color="onSurfaceMuted">{t('today.emptyBody')}</AppText>
                <View style={{ marginTop: spacing.sm }}>
                  <Button label={t('today.logMeal')} onPress={() => openLog(true)} />
                </View>
              </View>
            ) : (
              <Meals rows={view.rows} onOpen={(id) => navigation.navigate('MealEditor', { mealId: id })} />
            )}
          </>
        )}
      </ScrollView>
    </Screen>
  );
}

function Meals({ rows, onOpen }: { rows: DayRow[]; onOpen: (id: string) => void }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const groups = MEAL_TYPES.map((type) => ({ type, rows: rows.filter((r) => r.mealType === type) }))
    .filter((g) => g.rows.length > 0);
  return (
    <View style={{ gap: spacing.lg }}>
      {groups.map((g) => (
        <View key={g.type} style={{ gap: spacing.xs }}>
          <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">
            {t(`meal.${g.type as MealType}`)}
          </AppText>
          {g.rows.map((r) => <MealRow key={r.id} row={r} onOpen={onOpen} />)}
        </View>
      ))}
    </View>
  );
}

function MealRow({ row, onOpen }: { row: DayRow; onOpen: (id: string) => void }) {
  const { t } = useTranslation();
  const { colors, spacing, minTouchTarget } = useTheme();
  const items = t('today.items', { first: row.names[0] ?? '', more: row.names.length - 1, count: row.names.length });
  const kcal = row.kcal == null ? null : formatInt(row.kcal);
  return (
    <Pressable
      accessibilityRole={row.editable ? 'button' : undefined}
      accessible
      accessibilityLabel={[t('today.a11yMeal', { type: t(`meal.${row.mealType as MealType}`), items, kcal: kcal ?? '–' }),
                           row.sync === 'synced' ? null : t(`today.sync.${row.sync}`)].filter(Boolean).join('. ')}
      accessibilityHint={row.editable ? t('today.editHint') : undefined}
      disabled={!row.editable}
      onPress={() => onOpen(row.id)}
      style={({ pressed }) => [styles.row, { minHeight: minTouchTarget, paddingVertical: spacing.sm, opacity: pressed ? 0.7 : 1,
                                             borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border }]}
    >
      <View style={styles.flex}>
        <AppText variant="body">{items}</AppText>
        {row.sync !== 'synced' ? (
          <AppText variant="caption" color={row.sync === 'pending' ? 'onSurfaceMuted' : 'warning'}>
            {t(`today.sync.${row.sync}`)}
          </AppText>
        ) : null}
      </View>
      {kcal != null ? <AppText variant="label" numeric>{t('today.kcal', { kcal })}</AppText> : null}
    </Pressable>
  );
}

function SessionCard({ date, onResume }: { date: string; onResume: () => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const plan = useActivePlan();
  const active = useActiveWorkout();
  const done = useDoneSessions();
  const start = useStartSession();
  useExerciseProgress(); // "last time" for the session, read now in case the gym has no signal
  const session = sessionOn(plan.data, date);
  if (!active.data && (!session || done.data?.has(session.id))) return null;
  const title = active.data
    ? plan.data?.sessions.find((s) => s.id === active.data?.plan_session_id)?.title ?? t('workout.free')
    : session!.title;
  return (
    <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('today.session.title')}</AppText>
      <AppText variant="headline">{title}</AppText>
      {!active.data && session ? (
        <AppText variant="caption" color="onSurfaceMuted">{t('today.session.exercises', { count: session.exercises.length })}</AppText>
      ) : null}
      <Button label={active.data ? t('today.session.resume') : t('today.session.start')}
              onPress={active.data ? onResume : () => void start(session)} />
    </View>
  );
}

function PhotoCard({ photo, onReview }: { photo: QueuedPhoto; onReview: () => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const problem = photoProblem(photo.last_error);
  const message = photo.state === 'failed' && (problem === 'no_food' || problem === 'unclear')
    ? t(`today.photo.${problem === 'no_food' ? 'noFood' : 'unclear'}`)
    : photo.state === 'waiting' && problem !== 'offline'
      ? t('today.photo.busy')
      : t(`today.photo.${photo.state}`);
  return (
    <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="body">{message}</AppText>
      {photo.state === 'ready' ? <Button label={t('today.photo.review')} onPress={onReview} /> : null}
      {photo.state === 'failed' ? (
        <View style={[styles.row, { gap: spacing.sm }]}>
          {canRetry(problem) ? (
            <Button variant="secondary" label={t('today.photo.retry')} onPress={() => void retryPhoto(photo.photo_id)} />
          ) : null}
          <Button variant="ghost" label={t('today.photo.discard')} onPress={() => void discardPhoto(photo.photo_id)} />
        </View>
      ) : null}
      {photo.state === 'waiting' ? (
        <Button variant="ghost" label={t('today.photo.discard')} onPress={() => void discardPhoto(photo.photo_id)} />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap' },
  flex: { flex: 1 },
  row: { flexDirection: 'row', alignItems: 'center' },
});

// Today (prd/08 §3): the calorie ring, the macros and today's meals, plus meal photos waiting
// for a connection or for confirmation. Meals saved on this phone show at once, before the
// server has them (an optimistic insert), marked "Not synced yet" until it does. The day's
// session and the coach card arrive with their milestones.
import React, { useMemo, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { type Meal, useDay } from '@/api/endpoints';
import { AppText, Button, CalorieRing, MacroBar, Screen, SkeletonList } from '@/components';
import { MEAL_TYPES, type MealType } from '@/features/log/draft';
import { usePendingMeals, usePhotos } from '@/features/log/hooks';
import { discardPhoto, retryPhoto } from '@/features/log/service';
import { useLog } from '@/features/log/store';
import { localDate } from '@/format/dates';
import { formatInt } from '@/format/numbers';
import type { SyncState } from '@/offline/meals';
import type { QueuedPhoto } from '@/offline/photos';
import type { TabScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { AccountSheet } from './AccountSheet';

interface Row {
  id: string;
  mealType: string;
  occurredAt: string;
  names: string[];
  kcal: number | null;
  sync: SyncState;
}

const fromServer = (m: Meal): Row => ({
  id: m.id, mealType: m.meal_type, occurredAt: m.occurred_at, names: m.items.map((i) => i.display_name),
  kcal: m.totals.kcal, sync: 'synced',
});

export function TodayScreen({ navigation }: TabScreenProps<'Today'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const date = localDate();
  const day = useDay(date);
  const pending = usePendingMeals(date);
  const photos = usePhotos();
  const openLog = useLog((s) => s.setSheetOpen);
  const [account, setAccount] = useState(false);

  const view = useMemo(() => {
    const server = day.data?.meals ?? [];
    const known = new Set(server.map((m) => m.id));
    const extra = (pending.data ?? []).filter((p) => !known.has(p.id));
    const add = (pick: (x: NonNullable<(typeof extra)[number]['totals']>) => number) =>
      extra.reduce((sum, p) => sum + (p.totals ? pick(p.totals) : 0), 0);
    const s = day.data?.summary;
    const rows: Row[] = [
      ...server.map(fromServer),
      ...extra.map((p) => ({ id: p.id, mealType: p.meal_type, occurredAt: p.occurred_at, names: p.names,
                             kcal: p.totals?.kcal ?? null, sync: p.sync })),
    ].sort((a, b) => Date.parse(a.occurredAt) - Date.parse(b.occurredAt));
    return {
      rows,
      kcal: (s?.kcal ?? 0) + add((x) => x.kcal),
      protein: (s?.protein_g ?? 0) + add((x) => x.protein_g),
      carbs: (s?.carbs_g ?? 0) + add((x) => x.carbs_g),
      fat: (s?.fat_g ?? 0) + add((x) => x.fat_g),
      targets: s?.targets ?? null,
    };
  }, [day.data, pending.data]);

  const loading = day.isPending && !day.isError && view.rows.length === 0;
  const queued = photos.data ?? [];

  return (
    <Screen>
      <View style={[styles.header, { paddingTop: spacing.md, paddingBottom: spacing.sm }]}>
        <AppText variant="title" accessibilityRole="header" style={styles.flex}>
          {t('today.title')}
        </AppText>
        <Button variant="ghost" label={t('account.open')} onPress={() => setAccount(true)} />
      </View>
      <ScrollView
        contentContainerStyle={{ gap: spacing.xl, paddingBottom: spacing.xxl }}
        refreshControl={<RefreshControl refreshing={day.isRefetching} onRefresh={() => void day.refetch()} />}
      >
        {day.isError && !day.data ? (
          <View style={{ gap: spacing.sm }}>
            <AppText variant="body" color="onSurfaceMuted">{t('today.loadError')}</AppText>
            <Button variant="secondary" label={t('state.retry')} onPress={() => void day.refetch()} />
          </View>
        ) : null}

        {queued.map((p) => (
          <PhotoCard key={p.photo_id} photo={p} onReview={() => navigation.navigate('Review', { draftId: p.photo_id, photoId: p.photo_id })} />
        ))}

        {loading ? (
          <SkeletonList rows={3} />
        ) : (
          <>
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
            {view.rows.length === 0 ? (
              <View style={{ gap: spacing.sm }}>
                <AppText variant="headline" accessibilityRole="header">{t('today.emptyTitle')}</AppText>
                <AppText variant="body" color="onSurfaceMuted">{t('today.emptyBody')}</AppText>
                <View style={{ marginTop: spacing.sm }}>
                  <Button label={t('today.logMeal')} onPress={() => openLog(true)} />
                </View>
              </View>
            ) : (
              <Meals rows={view.rows} />
            )}
          </>
        )}
      </ScrollView>
      <AccountSheet visible={account} onClose={() => setAccount(false)} />
    </Screen>
  );
}

function Meals({ rows }: { rows: Row[] }) {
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
          {g.rows.map((r) => <MealRow key={r.id} row={r} />)}
        </View>
      ))}
    </View>
  );
}

function MealRow({ row }: { row: Row }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const items = t('today.items', { first: row.names[0] ?? '', more: row.names.length - 1, count: row.names.length });
  const kcal = row.kcal == null ? null : formatInt(row.kcal);
  return (
    <View
      accessible
      accessibilityLabel={[t('today.a11yMeal', { type: t(`meal.${row.mealType as MealType}`), items, kcal: kcal ?? '–' }),
                           row.sync === 'synced' ? null : t(`today.sync.${row.sync}`)].filter(Boolean).join('. ')}
      style={[styles.row, { paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border }]}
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
    </View>
  );
}

function PhotoCard({ photo, onReview }: { photo: QueuedPhoto; onReview: () => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  return (
    <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="body">{t(`today.photo.${photo.state}`)}</AppText>
      {photo.state === 'ready' ? <Button label={t('today.photo.review')} onPress={onReview} /> : null}
      {photo.state === 'failed' ? (
        <View style={[styles.row, { gap: spacing.sm }]}>
          <Button variant="secondary" label={t('today.photo.retry')} onPress={() => void retryPhoto(photo.photo_id)} />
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
  header: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
  row: { flexDirection: 'row', alignItems: 'center' },
});

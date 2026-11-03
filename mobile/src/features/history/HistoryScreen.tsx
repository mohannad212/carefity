// Day history (prd/08 §3): every logged meal, newest first, by day, loaded page by page from
// `GET /meals` (cursor) as the list scrolls. FlashList keeps long histories at 60 fps (§10).
// A meal opens the meal editor.
import React, { useMemo } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { FlashList } from '@shopify/flash-list';
import { useTranslation } from 'react-i18next';

import { type Meal, useMeals } from '@/api/endpoints';
import { AppText, Screen, SkeletonList, StateView } from '@/components';
import { formatDay } from '@/format/dates';
import { deviceLocale } from '@/i18n';
import { formatInt } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

type Row = { kind: 'day'; date: string; kcal: number } | { kind: 'meal'; meal: Meal };

/** Day headings between the meals, each with that day's total from the meals listed. */
export function historyRows(meals: Meal[]): Row[] {
  const rows: Row[] = [];
  let header: { kind: 'day'; date: string; kcal: number } | null = null;
  for (const meal of meals) {
    if (header === null || header.date !== meal.local_date) {
      header = { kind: 'day', date: meal.local_date, kcal: 0 };
      rows.push(header);
    }
    header.kcal += meal.totals.kcal;
    rows.push({ kind: 'meal', meal });
  }
  return rows;
}

export function HistoryScreen({ navigation }: AppScreenProps<'History'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const meals = useMeals();
  const rows = useMemo(() => historyRows(meals.data?.pages.flatMap((p) => p.items) ?? []), [meals.data]);

  const state = meals.isPending
    ? { kind: 'loading' as const }
    : meals.isError && rows.length === 0
      ? { kind: 'error' as const, error: meals.error, onRetry: () => void meals.refetch() }
      : rows.length === 0
        ? { kind: 'empty' as const, title: t('history.emptyTitle'), body: t('history.emptyBody') }
        : { kind: 'content' as const };

  return (
    <Screen style={{ paddingTop: spacing.lg }}>
      <AppText variant="title" accessibilityRole="header" style={{ marginBottom: spacing.md }}>{t('history.title')}</AppText>
      <StateView state={state}>
        <FlashList
          data={rows}
          keyExtractor={(r) => (r.kind === 'day' ? `d-${r.date}` : r.meal.id)}
          getItemType={(r) => r.kind}
          onEndReached={() => {
            if (meals.hasNextPage && !meals.isFetchingNextPage) void meals.fetchNextPage();
          }}
          onEndReachedThreshold={0.5}
          ListFooterComponent={meals.isFetchingNextPage ? <SkeletonList rows={2} /> : null}
          renderItem={({ item }) =>
            item.kind === 'day' ? (
              <View style={[styles.row, { paddingTop: spacing.lg, paddingBottom: spacing.xs }]}>
                <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header" style={styles.flex}>
                  {formatDay(item.date, deviceLocale())}
                </AppText>
                <AppText variant="label" color="onSurfaceMuted" numeric>{t('today.kcal', { kcal: formatInt(item.kcal) })}</AppText>
              </View>
            ) : (
              <MealRow meal={item.meal} onPress={() => navigation.navigate('MealEditor', { mealId: item.meal.id })} />
            )
          }
        />
      </StateView>
    </Screen>
  );
}

function MealRow({ meal, onPress }: { meal: Meal; onPress: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing, minTouchTarget } = useTheme();
  const names = meal.items.map((i) => i.display_name);
  const items = t('today.items', { first: names[0] ?? '', more: names.length - 1, count: names.length });
  const type = t(`meal.${meal.meal_type}`, { defaultValue: meal.meal_type });
  const kcal = formatInt(meal.totals.kcal);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={t('today.a11yMeal', { type, items, kcal })}
      accessibilityHint={t('today.editHint')}
      onPress={onPress}
      style={({ pressed }) => [styles.row, {
        minHeight: minTouchTarget, paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth,
        borderColor: colors.border, opacity: pressed ? 0.7 : 1, gap: spacing.md,
      }]}
    >
      <View style={styles.flex}>
        <AppText variant="caption" color="onSurfaceMuted">{type}</AppText>
        <AppText variant="body">{items}</AppText>
      </View>
      <AppText variant="label" numeric>{t('today.kcal', { kcal })}</AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
});

// Food search (prd/08 §3): recent foods first, then results as the user types (2+ letters).
// It serves two paths: picking the food for one item of a draft ("Something else" on the
// review), or starting a new meal from a food, which opens the same review with that food.
import React, { useEffect, useState } from 'react';
import { FlatList, Pressable, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { type RecentItem, type SearchItem, useFoodSearch, useRecentFoods } from '@/api/endpoints';
import { track } from '@/analytics/posthog';
import { newId } from '@/api/ids';
import { AppText, Screen, SkeletonList, TextField } from '@/components';
import { formatInt } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { draftFromFood, withFood } from './draft';
import { useDebounced } from './hooks';
import { useLog } from './store';

type Food = SearchItem | RecentItem;

export function FoodSearchScreen({ navigation, route }: AppScreenProps<'FoodSearch'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const params = route.params ?? {};
  const [query, setQuery] = useState(params.query ?? '');
  const settled = useDebounced(query.trim(), 300);
  const search = useFoodSearch(settled);
  const recent = useRecentFoods();
  const put = useLog((s) => s.put);
  const updateItem = useLog((s) => s.updateItem);

  const pick = (food: Food) => {
    if (params.draftId && params.itemKey) {
      updateItem(params.draftId, params.itemKey, (item) => withFood(item, food, null, []));
      navigation.goBack();
      return;
    }
    const draft = draftFromFood(
      { id: food.id, name: food.name, lastQuantityG: 'last_quantity_g' in food ? food.last_quantity_g : null }, () => newId(),
    );
    put(draft);
    navigation.replace('Review', { draftId: draft.id });
  };

  const searching = settled.length >= 2;
  const count = search.data?.items.length;
  useEffect(() => {
    if (count == null) return;
    track('food_search_performed', { results_bucket: count === 0 ? '0' : count < 5 ? '1-4' : count < 25 ? '5-24' : '25+' });
  }, [count, settled]);
  const items: Food[] = searching ? (search.data?.items ?? []) : (recent.data?.items ?? []);
  const loading = searching ? search.isPending : recent.isPending;
  const heading = searching ? t('log.find.results') : recent.data?.items.length ? t('log.find.recent') : null;

  return (
    <Screen style={{ paddingTop: spacing.lg, gap: spacing.md }}>
      <AppText variant="title" accessibilityRole="header">{t('log.find.title')}</AppText>
      <TextField testID="search-input" label={t('log.find.field')} value={query} onChangeText={setQuery} autoFocus autoCorrect={false}
                 returnKeyType="search" />
      {query.trim().length === 1 ? <AppText variant="caption" color="onSurfaceMuted">{t('log.find.tooShort')}</AppText> : null}
      {heading ? <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{heading}</AppText> : null}
      {loading && (searching || recent.fetchStatus !== 'idle') ? (
        <SkeletonList rows={4} />
      ) : (
        <FlatList
          data={items}
          keyExtractor={(f) => f.id}
          keyboardShouldPersistTaps="handled"
          renderItem={({ item }) => <FoodRow food={item} onPress={() => pick(item)} />}
          ListEmptyComponent={searching && search.isSuccess ? (
            <AppText variant="body" color="onSurfaceMuted">{t('log.find.none', { q: settled })}</AppText>
          ) : undefined}
        />
      )}
    </Screen>
  );
}

function FoodRow({ food, onPress }: { food: Food; onPress: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing, minTouchTarget } = useTheme();
  const per100 = t('log.find.per100', { kcal: formatInt(food.kcal_per_100g) });
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={[food.name, food.brand, per100].filter(Boolean).join(', ')}
      onPress={onPress}
      style={({ pressed }) => [styles.row, {
        minHeight: minTouchTarget, paddingVertical: spacing.md, borderBottomWidth: StyleSheet.hairlineWidth,
        borderColor: colors.border, opacity: pressed ? 0.7 : 1,
      }]}
    >
      <View style={styles.flex}>
        <AppText variant="body">{food.name}</AppText>
        {food.brand ? <AppText variant="caption" color="onSurfaceMuted">{t('log.find.brand', { brand: food.brand })}</AppText> : null}
      </View>
      <AppText variant="caption" color="onSurfaceMuted" numeric>{per100}</AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  flex: { flex: 1 },
});

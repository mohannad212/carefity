// The review before Save (prd/08 §4.1, tap 3): each item with its food, portion range and
// cooking method, the live numbers, and Save. On a confident single item everything is
// pre-filled and Save is the only tap. Side paths: confirm or correct the food (the
// candidates, or search), move the portion slider, pick a cooking method (only when the food
// has more than one), change the meal.
//
// For a photo it first follows the photo queue: recognising, then the result; offline, the
// photo waits on the phone and this screen says so.
import React, { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { newId } from '@/api/ids';
import { type Meal, useFoodLabels, useNutritionPreview } from '@/api/endpoints';
import {
  AppText, Button, Chips, CookingMethodPicker, ErrorState, FoodClassPicker, MacroBar, RangeSlider, Screen, Sheet,
  SkeletonList, type Candidate,
} from '@/components';
import { track } from '@/analytics/posthog';
import { formatInt } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import {
  type Draft, type DraftItem, MEAL_TYPES, blockReason, draftFromMeal, draftFromRecognition, previewItems, sliderBounds,
  withFood,
} from './draft';
import { useDebounced, usePhoto } from './hooks';
import { canRetry, photoProblem } from './photoProblem';
import { deleteLoggedMeal, discardPhoto, foodForCandidate, loadMeal, retryPhoto, saveDraft, saveEdit } from './service';
import { useLog } from './store';

export function ReviewScreen({ navigation, route }: AppScreenProps<'Review'>) {
  const { draftId, photoId } = route.params;
  const draft = useLog((s) => s.drafts[draftId]);
  const put = useLog((s) => s.put);
  const photo = usePhoto(photoId ?? '');
  const result = photoId ? photo.data?.result : null;

  // A photo's draft is made once, when its recognition is in.
  useEffect(() => {
    if (!draft && photoId && photo.data?.state === 'ready' && result) {
      put(draftFromRecognition(photoId, photo.data.captured_at, result, () => newId()));
    }
  }, [draft, photoId, photo.data, result, put]);

  if (draft) return <DraftView draft={draft} onDone={() => navigation.popToTop()} navigation={navigation} />;
  if (!photoId) return <Screen />;
  return <PhotoStatus photoId={photoId} state={photo.data?.state ?? 'recognising'}
                      lastError={photo.data?.last_error ?? null} navigation={navigation} />;
}

function PhotoStatus({ photoId, state, lastError, navigation }: {
  photoId: string; state: string; lastError: string | null; navigation: AppScreenProps<'Review'>['navigation'];
}) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  if (state === 'recognising' || state === 'ready') {
    return (
      <Screen style={{ paddingTop: spacing.xl, gap: spacing.md }}>
        <AppText variant="headline" accessibilityRole="header" accessibilityLiveRegion="polite">
          {t('log.review.recognising')}
        </AppText>
        <SkeletonList rows={3} />
      </Screen>
    );
  }
  const waiting = state === 'waiting';
  const problem = photoProblem(lastError);
  // A waiting photo is offline or the server is busy; a failed one says why it can't be read.
  const key = waiting
    ? (problem === 'offline' ? 'waiting' : 'busy')
    : problem === 'no_food' ? 'noFood' : problem === 'unclear' ? 'unclear' : 'failed';
  const searchInstead = () => {
    void discardPhoto(photoId);
    navigation.replace('FoodSearch');
  };
  return (
    <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
      <AppText variant="title" accessibilityRole="header">{t(`log.review.${key}Title`)}</AppText>
      <AppText variant="body" color="onSurfaceMuted">{t(`log.review.${key}Body`)}</AppText>
      {waiting ? (
        <Button block label={t('log.review.done')} onPress={() => navigation.popToTop()} />
      ) : canRetry(problem) ? (
        <>
          <Button block label={t('log.review.retry')} onPress={() => void retryPhoto(photoId)} />
          <Button block variant="secondary" label={t('log.review.searchInstead')} onPress={searchInstead} />
        </>
      ) : (
        <>
          <Button block label={t('log.review.retake')} onPress={() => {
            void discardPhoto(photoId);
            navigation.replace('Camera');
          }} />
          <Button block variant="secondary" label={t('log.review.searchInstead')} onPress={searchInstead} />
        </>
      )}
    </Screen>
  );
}

type Nav = AppScreenProps<'Review'>['navigation'] | AppScreenProps<'MealEditor'>['navigation'];

/**
 * The meal editor (prd/08 §3): the same review, for a meal already logged. Save replaces it
 * (`PUT` with its `row_version`); Delete asks once, then removes it. Both work offline.
 */
export function MealEditorScreen({ navigation, route }: AppScreenProps<'MealEditor'>) {
  const { mealId } = route.params;
  const queryClient = useQueryClient();
  const draft = useLog((s) => s.drafts[mealId]);
  const put = useLog((s) => s.put);
  const [meal, setMeal] = useState<Meal | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    loadMeal(queryClient, mealId).then((m) => {
      if (!live) return;
      setMeal(m);
      put(draftFromMeal(m));
    }, (e: unknown) => live && setError(e));
    return () => {
      live = false;
    };
  }, [queryClient, mealId, put, attempt]);

  if (draft && meal) return <DraftView draft={draft} meal={meal} onDone={() => navigation.goBack()} navigation={navigation} />;
  if (error) {
    return (
      <Screen>
        <ErrorState error={error} onRetry={() => {
          setError(null);
          setAttempt((n) => n + 1);
        }} />
      </Screen>
    );
  }
  return <Screen><SkeletonList rows={3} /></Screen>;
}

function DraftView({ draft, meal, onDone, navigation }: {
  draft: Draft; meal?: Meal; onDone: () => void; navigation: Nav;
}) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const update = useLog((s) => s.update);
  const drop = useLog((s) => s.drop);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const itemsKey = useDebounced(JSON.stringify(previewItems(draft)));
  const preview = useNutritionPreview(JSON.parse(itemsKey) as ReturnType<typeof previewItems>);
  const totals = preview.data?.totals ?? null;
  const blocked = blockReason(draft);
  // Preview items come back in the order sent: the draft's items that have a food and an amount.
  const sent = draft.items.filter((i) => i.foodId != null && i.quantityG > 0).map((i) => i.key);
  const kcalOf = (key: string) => {
    const index = sent.indexOf(key);
    return index < 0 ? null : (preview.data?.items[index]?.kcal ?? null);
  };

  const save = async () => {
    setSaving(true);
    setSaveError(false);
    try {
      const fresh = preview.data && itemsKey === JSON.stringify(previewItems(draft)) ? preview.data.totals : null;
      const totalsNow = fresh ? { kcal: fresh.kcal, protein_g: fresh.protein_g, carbs_g: fresh.carbs_g, fat_g: fresh.fat_g } : null;
      if (meal) await saveEdit(queryClient, meal, draft, totalsNow);
      else await saveDraft(queryClient, draft, totalsNow);
      drop(draft.id);
      onDone();
    } catch {
      track('meal_log_failed', { reason_code: 'local_save' });
      setSaveError(true);
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!meal) return;
    setConfirmDelete(false);
    setSaving(true);
    try {
      await deleteLoggedMeal(queryClient, meal);
      drop(draft.id);
      onDone();
    } catch {
      setSaveError(true);
      setSaving(false);
    }
  };

  if (draft.items.length === 0) {
    return (
      <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
        <AppText variant="title" accessibilityRole="header">{t('log.review.noFoodTitle')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('log.review.noFoodBody')}</AppText>
        <Button block label={t('log.review.retake')} onPress={() => {
          if (draft.photoId) void discardPhoto(draft.photoId);
          drop(draft.id);
          navigation.replace('Camera');
        }} />
        <Button block variant="secondary" label={t('log.review.searchInstead')} onPress={() => {
          if (draft.photoId) void discardPhoto(draft.photoId);
          drop(draft.id);
          navigation.replace('FoodSearch');
        }} />
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingVertical: spacing.lg }}>
        <View style={{ gap: spacing.xs }}>
          <AppText variant="title" accessibilityRole="header">{meal ? t('log.edit.title') : t('log.review.title')}</AppText>
          {draft.aiScansLeft != null ? (
            <AppText variant="caption" color="onSurfaceMuted">
              {draft.aiScansLeft > 0 ? t('log.review.aiScans', { count: draft.aiScansLeft }) : t('log.review.aiScansNone')}
            </AppText>
          ) : null}
        </View>

        {draft.items.map((item) => (
          <ItemEditor
            key={item.key}
            draft={draft}
            item={item}
            kcal={kcalOf(item.key)}
            onSearch={(query) => navigation.navigate('FoodSearch', { draftId: draft.id, itemKey: item.key, query })}
          />
        ))}

        <Chips
          label={t('meal.type')}
          options={MEAL_TYPES.map((m) => ({ value: m, label: t(`meal.${m}`) }))}
          value={draft.mealType}
          onChange={(mealType) => update(draft.id, { mealType })}
        />

        <View style={{ gap: spacing.sm }}>
          <View style={styles.row}>
            <AppText variant="headline" style={styles.flex}>{t('log.review.total')}</AppText>
            <AppText variant="headline" numeric>
              {totals ? t('log.review.totalKcal', { kcal: formatInt(totals.kcal) }) : '–'}
            </AppText>
          </View>
          {totals ? (
            <View style={{ gap: spacing.sm }}>
              <MacroBar macro="protein" grams={totals.protein_g} target={null} />
              <MacroBar macro="carbs" grams={totals.carbs_g} target={null} />
              <MacroBar macro="fat" grams={totals.fat_g} target={null} />
            </View>
          ) : null}
        </View>

        <View style={{ gap: spacing.sm }}>
          {blocked === 'unconfirmed' ? (
            <AppText variant="caption" color="onSurfaceMuted">{t('log.review.confirmFirst')}</AppText>
          ) : null}
          {saveError ? <AppText variant="caption" color="danger">{t('log.review.saveError')}</AppText> : null}
          <Button block testID="review-save" label={t('log.review.save')} busy={saving} disabled={blocked != null} onPress={() => void save()} />
          {meal ? (
            <Button block variant="ghost" label={t('log.edit.delete')} disabled={saving} onPress={() => setConfirmDelete(true)} />
          ) : null}
        </View>
      </ScrollView>
      <Sheet visible={confirmDelete} title={t('log.edit.deleteTitle')} onClose={() => setConfirmDelete(false)}>
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('log.edit.deleteBody')}</AppText>
          <Button block label={t('log.edit.deleteConfirm')} onPress={() => void remove()} />
          <Button block variant="ghost" label={t('log.edit.keep')} onPress={() => setConfirmDelete(false)} />
        </View>
      </Sheet>
    </Screen>
  );
}

function ItemEditor({ draft, item, kcal, onSearch }: {
  draft: Draft; item: DraftItem; kcal: number | null; onSearch: (query?: string) => void;
}) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const updateItem = useLog((s) => s.updateItem);
  const removeItem = useLog((s) => s.removeItem);
  const labels = useFoodLabels();
  const [choosing, setChoosing] = useState(!item.confirmed);
  const [resolving, setResolving] = useState<string | null>(null);
  const [resolveFailed, setResolveFailed] = useState(false);
  const change = (fn: (i: DraftItem) => DraftItem) => updateItem(draft.id, item.key, fn);

  const pickCandidate = async (candidate: Candidate) => {
    setResolving(candidate.label);
    setResolveFailed(false);
    try {
      const food = await foodForCandidate(candidate);
      if (!food) {
        setResolveFailed(true);
        onSearch(candidate.display_name);
        return;
      }
      const methods = labels.data?.labels.find((l) => l.key === candidate.label)?.cooking_methods ?? [];
      change((i) => withFood(i, food, candidate.label, methods));
      setChoosing(false);
    } catch {
      setResolveFailed(true);
    } finally {
      setResolving(null);
    }
  };

  const bounds = sliderBounds(item);
  const showPicker = choosing && item.candidates.length > 0;
  return (
    <View style={{ gap: spacing.md, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <View style={styles.row}>
        <AppText variant="headline" style={styles.flex}>{item.displayName || t('log.review.chooseFood')}</AppText>
        {kcal != null && item.confirmed ? (
          <AppText variant="label" numeric>{t('log.review.itemKcal', { kcal: formatInt(kcal) })}</AppText>
        ) : null}
      </View>

      {!item.confirmed && item.foodId ? (
        <View style={[styles.row, { gap: spacing.sm, flexWrap: 'wrap' }]}>
          <AppText variant="body" style={styles.flex}>{t('log.review.isIt', { name: item.displayName })}</AppText>
          <Button label={t('log.review.yes')} onPress={() => {
            change((i) => ({ ...i, confirmed: true }));
            setChoosing(false);
          }} />
        </View>
      ) : null}

      {showPicker ? (
        <FoodClassPicker
          candidates={item.candidates}
          selected={resolving ?? (item.confirmed ? item.chosenLabel : null)}
          onSelect={(label) => {
            const c = item.candidates.find((x) => x.label === label);
            if (c) void pickCandidate(c);
          }}
          onSearch={() => onSearch()}
        />
      ) : null}
      {!item.confirmed && item.candidates.length === 0 ? (
        <Button variant="secondary" label={t('log.review.chooseFood')} onPress={() => onSearch()} />
      ) : null}
      {resolveFailed ? <AppText variant="caption" color="warning">{t('log.review.resolveFailed')}</AppText> : null}
      {item.attribution ? <AppText variant="caption" color="onSurfaceMuted">{item.attribution}</AppText> : null}

      <RangeSlider
        label={t('log.review.portion')}
        min={bounds.min}
        max={bounds.max}
        step={5}
        value={Math.min(bounds.max, Math.max(bounds.min, item.quantityG))}
        band={item.range ? { from: item.range.min, to: item.range.max } : undefined}
        onChange={(quantityG) => change((i) => ({ ...i, quantityG }))}
        format={(g) => t('log.review.grams', { grams: formatInt(g) })}
      />

      {item.cookingMethods.length > 1 ? (
        <CookingMethodPicker methods={item.cookingMethods} value={item.cookingMethod}
                             onChange={(cookingMethod) => change((i) => ({ ...i, cookingMethod }))} />
      ) : null}

      <View style={[styles.row, { gap: spacing.sm }]}>
        {item.confirmed && !choosing ? (
          <Button variant="ghost" label={t('log.review.change')} onPress={() => (item.candidates.length ? setChoosing(true) : onSearch())} />
        ) : null}
        {draft.items.length > 1 ? (
          <Button variant="ghost" label={t('log.review.remove')} onPress={() => removeItem(draft.id, item.key)} />
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
});

// The Progress tab (prd/08 §2). For now: check-ins (prd/07 §4). The latest one's three photos
// and date, when the next is due (every 4 weeks, prd/07 §7), what the photos are for, and a new
// check-in. The photos are the user's own record: they never reach the coach's language model
// and get no score (prd/00 D16, prd/07 B9); the plan is personalised from InBody results (B1).
// The weight trend, InBody and the comparison screen arrive with the rest of the progress update.
import React from 'react';
import { Image, ScrollView, View } from 'react-native';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { AppText, Button, Screen, Sheet } from '@/components';
import { formatDay, localDate } from '@/format/dates';
import type { TabScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { VIEWS, checkinKeys, deleteCheckin, latestCheckin, nextDue } from './checkin/service';
import { InBodyCard } from './inbody/InBodyCard';
import { WeightCard } from './weight/WeightCard';

export function ProgressScreen({ navigation }: TabScreenProps<'Progress'>) {
  const { t } = useTranslation();
  const { spacing, colors, radii } = useTheme();
  // Signed photo URLs last 5 minutes, so refetch whenever the tab is shown again.
  const queryClient = useQueryClient();
  const [confirmDelete, setConfirmDelete] = React.useState(false);
  const [deleting, setDeleting] = React.useState(false);
  const latest = useQuery({ queryKey: checkinKeys.latest, queryFn: () => latestCheckin(), staleTime: 60_000 });
  React.useEffect(() => navigation.addListener('focus', () => void latest.refetch()), [navigation, latest]);

  const last = latest.data ?? null;
  const remove = async () => {
    if (!last) return;
    setDeleting(true);
    try {
      await deleteCheckin(last.id);
      await queryClient.invalidateQueries({ queryKey: ['checkins'] });
      setConfirmDelete(false);
    } finally {
      setDeleting(false);
    }
  };
  const due = last ? nextDue(last.local_date) : null;
  const dueNow = due != null && due <= localDate();

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('soon.progress.title')}</AppText>

        <WeightCard />
        <InBodyCard />

        {last ? (
          <View style={{ gap: spacing.md, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
            <AppText variant="headline">{t('progress.lastCheckin', { date: formatDay(last.local_date) })}</AppText>
            <View style={{ flexDirection: 'row', gap: spacing.sm }}>
              {VIEWS.map((view) => {
                const photo = last.photos[view];
                return (
                  <View key={view} style={{ flex: 1, gap: spacing.xs }}>
                    {photo ? (
                      <Image
                        source={{ uri: photo.thumb_url }}
                        style={{ width: '100%', aspectRatio: 3 / 4, borderRadius: radii.sm, backgroundColor: colors.track }}
                        accessibilityLabel={t(`checkin.view.${view}`)}
                      />
                    ) : null}
                    <AppText variant="caption" color="onSurfaceMuted">{t(`checkin.view.${view}`)}</AppText>
                  </View>
                );
              })}
            </View>
            <Button label={t('compare.open')} variant="secondary" block onPress={() => navigation.navigate('CheckinCompare')} />
            <Button label={t('progress.deleteCheckin')} variant="ghost" tone="danger" block onPress={() => setConfirmDelete(true)} />
            <AppText variant="body" color={dueNow ? 'accent' : 'onSurfaceMuted'}>
              {dueNow ? t('progress.dueNow') : t('progress.nextDue', { date: formatDay(due!) })}
            </AppText>
          </View>
        ) : null}

        <View style={{ gap: spacing.sm }}>
          <AppText variant="headline">{t('progress.whyTitle')}</AppText>
          <AppText variant="body" color="onSurfaceMuted">{t('progress.why')}</AppText>
          <AppText variant="body" color="onSurfaceMuted">{t('progress.whyPlan')}</AppText>
        </View>

        <Button
          label={last ? t('progress.anotherCheckin') : t('progress.newCheckin')}
          variant={last && !dueNow ? 'secondary' : 'primary'}
          block
          onPress={() => navigation.navigate('Checkin')}
        />
        {latest.isError ? <AppText variant="body" color="danger">{t('checkin.error.generic')}</AppText> : null}
      </ScrollView>

      <Sheet visible={confirmDelete} title={t('progress.deleteTitle')} onClose={() => setConfirmDelete(false)}>
        <View style={{ gap: spacing.md }}>
          <AppText variant="body">{t('progress.deleteBody')}</AppText>
          <Button label={t('progress.deleteConfirm')} busy={deleting} block onPress={() => void remove()} />
          <Button label={t('progress.keep')} variant="ghost" block onPress={() => setConfirmDelete(false)} />
        </View>
      </Sheet>
    </Screen>
  );
}

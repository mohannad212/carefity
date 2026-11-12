// Privacy & consents (prd/08 §3, prd/12 L2, L4): each choice, what it does, and a switch.
// - "Use AI for unusual foods" is the recognition fallback (`ai_food_fallback`, prd/03 §5.6).
// - "Help improve recognition" is `images_train`: withdrawing it deletes the photos kept for
//   training, so the user confirms that first (PR-7).
// - "Store my check-in photos" is `body_photos_store` (prd/07 §4.8): withdrawing it deletes every
//   check-in photo (the dated check-ins stay), after the same confirmation.
// - "Product analytics" is the `analytics` consent. In the EEA, UK and Switzerland it is off
//   until granted; elsewhere it is on until switched off (L4).
// - The three consents the account needs (terms, privacy, health data) are listed with their
//   versions; withdrawing those means deleting the account.
import React, { useState } from 'react';
import { ScrollView, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useConfig, useConsents, useMe } from '@/api/endpoints';
import { analyticsAllowed } from '@/analytics/posthog';
import { AppText, Button, Screen, Sheet, Toggle } from '@/components';
import { deviceRegion } from '@/i18n';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { NeedsConfirmation, setConsent, updateMe } from './service';

const REQUIRED = ['terms', 'privacy', 'health_data'] as const;

export function PrivacyScreen({ navigation }: AppScreenProps<'Privacy'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const config = useConfig();
  const consents = useConsents();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState(false);
  const [confirming, setConfirming] = useState<'images_train' | 'body_photos_store' | null>(null);

  const run = async (key: string, action: () => Promise<unknown>) => {
    setBusy(key);
    setError(false);
    try {
      await action();
    } catch (e) {
      if (e instanceof NeedsConfirmation) setConfirming(key === 'photos' ? 'body_photos_store' : 'images_train');
      else setError(true);
    } finally {
      setBusy(null);
    }
  };

  const legal = config.data?.legal ?? {};
  const granted = (purpose: string) => consents.data?.[purpose]?.granted ?? me.data?.consents[purpose];
  const imagesTrain = granted('images_train') === true;
  const analyticsOn = analyticsAllowed(deviceRegion(), granted('analytics'));
  const imagesVersion = legal.images_train ?? consents.data?.images_train?.document_version ?? '';
  const photosOn = granted('body_photos_store') === true;
  const photosVersion = legal.body_photos_store ?? consents.data?.body_photos_store?.document_version ?? '';
  const versionOf = (purpose: 'images_train' | 'body_photos_store') => (purpose === 'images_train' ? imagesVersion : photosVersion);
  const analyticsVersion = legal.privacy ?? '';
  const ready = !!me.data && !!config.data;

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('privacy.title')}</AppText>
        <View style={{ gap: spacing.sm }}>
          <Toggle
            label={t('privacy.aiFallback')}
            detail={t('privacy.aiFallbackDetail')}
            value={me.data?.user.ai_food_fallback ?? true}
            disabled={!ready || busy != null}
            onChange={(v) => void run('ai', () => updateMe(queryClient, { ai_food_fallback: v }))}
          />
          <Toggle
            label={t('privacy.imagesTrain')}
            detail={t('privacy.imagesTrainDetail', { version: imagesVersion })}
            value={imagesTrain}
            disabled={!ready || busy != null || !imagesVersion}
            onChange={(v) => void run('images', () => setConsent(queryClient, 'images_train', v, imagesVersion))}
          />
          <Toggle
            label={t('privacy.bodyPhotos')}
            detail={t('privacy.bodyPhotosDetail')}
            value={photosOn}
            disabled={!ready || busy != null || !photosVersion}
            onChange={(v) => void run('photos', () => setConsent(queryClient, 'body_photos_store', v, photosVersion))}
          />
          <Toggle
            label={t('privacy.analytics')}
            detail={t('privacy.analyticsDetail')}
            value={analyticsOn}
            disabled={!ready || busy != null || !analyticsVersion}
            onChange={(v) => void run('analytics', () => setConsent(queryClient, 'analytics', v, analyticsVersion))}
          />
          {error ? <AppText variant="caption" color="danger">{t('settings.saveError')}</AppText> : null}
        </View>

        <View style={{ gap: spacing.sm }}>
          <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('privacy.required')}</AppText>
          {REQUIRED.map((p) => (
            <View key={p}>
              <AppText variant="body">{t(`privacy.doc.${p}`)}</AppText>
              <AppText variant="caption" color="onSurfaceMuted">
                {t('privacy.agreed', { version: consents.data?.[p]?.document_version ?? legal[p] ?? '' })}
              </AppText>
            </View>
          ))}
          <AppText variant="caption" color="onSurfaceMuted">{t('privacy.requiredBody')}</AppText>
          <Button variant="ghost" label={t('settings.delete')} onPress={() => navigation.navigate('DeleteAccount')} />
        </View>
      </ScrollView>

      <Sheet
        visible={confirming != null}
        title={t(confirming === 'body_photos_store' ? 'privacy.withdrawPhotosTitle' : 'privacy.withdrawTitle')}
        onClose={() => setConfirming(null)}
      >
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t(confirming === 'body_photos_store' ? 'privacy.withdrawPhotosBody' : 'privacy.withdrawBody')}</AppText>
          <Button block label={t('privacy.withdrawConfirm')} onPress={() => {
            const purpose = confirming!;
            setConfirming(null);
            void run(purpose === 'body_photos_store' ? 'photos' : 'images', async () => {
              await setConsent(queryClient, purpose, false, versionOf(purpose), true);
              if (purpose === 'body_photos_store') await queryClient.invalidateQueries({ queryKey: ['checkins'] });
            });
          }} />
          <Button block variant="ghost" label={t('privacy.keep')} onPress={() => setConfirming(null)} />
        </View>
      </Sheet>
    </Screen>
  );
}

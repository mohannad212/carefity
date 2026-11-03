// Update required (prd/08 §6.1, E2E-10): any `426` from the API means this version can no
// longer talk to the server. The screen blocks the app (nothing else would work) and links to
// the store; the link comes from the 426 itself, else from `/meta/config`.
import React from 'react';
import { Linking, Platform } from 'react-native';
import { useTranslation } from 'react-i18next';

import type { MetaConfig } from '@/api/endpoints';
import type { UpgradeRequired } from '@/api/status';
import { AppText, Button, Screen } from '@/components';
import { useTheme } from '@/theme';

export function storeUrl(required: UpgradeRequired, config: MetaConfig | undefined, os: string = Platform.OS): string | null {
  if (required.storeUrl) return required.storeUrl;
  const urls = config?.store_urls as Record<string, string | null | undefined> | undefined;
  return urls?.[os] ?? null;
}

export function UpdateRequiredScreen({ required, config }: { required: UpgradeRequired; config?: MetaConfig }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const url = storeUrl(required, config);
  return (
    <Screen style={{ justifyContent: 'center', gap: spacing.md }} testID="update-required">
      <AppText variant="title" accessibilityRole="header">{t('update.title')}</AppText>
      <AppText variant="body" color="onSurfaceMuted">
        {required.minVersion ? t('update.bodyVersion', { version: required.minVersion }) : t('update.body')}
      </AppText>
      {url ? <Button block label={t('update.open')} onPress={() => void Linking.openURL(url)} /> : null}
    </Screen>
  );
}

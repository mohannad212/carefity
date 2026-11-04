// The quiet outage banner (prd/08 §6.1): shown once the API has answered 503 for more than 10
// seconds, gone at the next successful answer. Logging still works meanwhile (the outbox).
import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { useTranslation } from 'react-i18next';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { UNAVAILABLE_BANNER_AFTER_MS, showUnavailableBanner, useApiStatus } from '@/api/status';
import { AppText } from '@/components';
import { useTheme } from '@/theme';

export function ServiceBanner() {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const insets = useSafeAreaInsets();
  const since = useApiStatus((s) => s.unavailableSince);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since == null) return;
    const wait = Math.max(0, since + UNAVAILABLE_BANNER_AFTER_MS - Date.now());
    const timer = setTimeout(() => setNow(Date.now()), wait);
    return () => clearTimeout(timer);
  }, [since]);
  if (!showUnavailableBanner(since, Math.max(now, Date.now()))) return null;
  return (
    <View accessibilityLiveRegion="polite" style={{ paddingTop: insets.top + spacing.xs, paddingBottom: spacing.sm,
                                                    paddingHorizontal: spacing.lg, backgroundColor: colors.surfaceRaised }}>
      <AppText variant="caption">{t('system.unavailable')}</AppText>
    </View>
  );
}

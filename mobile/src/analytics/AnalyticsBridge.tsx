// Keeps analytics in step with the signed-in user: their `analytics` consent, the device's
// region, and the properties sent with every event (prd/13 §5). Renders nothing.
import { useEffect } from 'react';
import { Platform } from 'react-native';
import Constants from 'expo-constants';

import { useMe } from '@/api/endpoints';
import { useAuth } from '@/features/auth/store';
import { deviceRegion } from '@/i18n';

import { analytics } from './posthog';

/** The ISO week of a date, e.g. "2026-W45" (`signup_week`). */
export function isoWeek(date: Date): string {
  const d = new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()));
  const day = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 4 - day);
  const start = new Date(Date.UTC(d.getUTCFullYear(), 0, 1));
  const week = Math.ceil(((d.getTime() - start.getTime()) / 86_400_000 + 1) / 7);
  return `${d.getUTCFullYear()}-W${String(week).padStart(2, '0')}`;
}

export function AnalyticsBridge() {
  const signedIn = useAuth((s) => s.status === 'signedIn');
  const me = useMe(signedIn);
  const data = signedIn ? me.data : undefined;
  useEffect(() => {
    analytics.update({
      region: deviceRegion(),
      consent: data?.consents.analytics,
      userId: data?.user.id ?? null,
      common: {
        platform: Platform.OS,
        app_version: Constants.expoConfig?.version ?? 'unknown',
        ...(data ? { tier: data.entitlement.tier, unit_system: data.user.unit_system,
                     signup_week: isoWeek(new Date(data.user.created_at)) } : {}),
      },
    });
    if (!signedIn) analytics.signOut();
  }, [signedIn, data]);
  return null;
}

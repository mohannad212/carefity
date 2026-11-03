// Where a signed-in user lands until S6 brings the tabs (Today, Train, Log, Coach, Progress).
// It greets the user from `/me` and offers sign-out, which warns first when changes on this
// phone haven't synced yet, because signing out deletes them (prd/08 §4.6, §7).
import React, { useState } from 'react';
import { View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useMe } from '@/api/endpoints';
import { AppText, Button, Screen, Sheet } from '@/components';
import { endSession } from '@/features/auth/store';
import { unsyncedChanges } from '@/offline';
import { useTheme } from '@/theme';

export function HomeScreen() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const [unsynced, setUnsynced] = useState(0);
  const [busy, setBusy] = useState(false);

  const signOut = async (force = false) => {
    const pending = force ? 0 : await unsyncedChanges();
    if (pending > 0) {
      setUnsynced(pending);
      return;
    }
    setUnsynced(0);
    setBusy(true);
    await endSession(queryClient);
  };

  const name = me.data?.user.display_name;
  return (
    <Screen>
      <View style={{ flex: 1, justifyContent: 'center', gap: spacing.md }}>
        <AppText variant="title" accessibilityRole="header">
          {name ? t('home.hello', { name }) : t('home.helloAnon')}
        </AppText>
        <AppText variant="body" color="onSurfaceMuted">
          {t('home.soon')}
        </AppText>
        <Button variant="secondary" busy={busy} label={t('home.signOut')} onPress={() => void signOut()} />
      </View>
      <Sheet visible={unsynced > 0} title={t('home.unsyncedTitle')} onClose={() => setUnsynced(0)}>
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('home.unsyncedBody', { count: unsynced })}</AppText>
          <Button block label={t('home.stay')} onPress={() => setUnsynced(0)} />
          <Button block variant="ghost" label={t('home.signOutAnyway')} onPress={() => void signOut(true)} />
        </View>
      </Sheet>
    </Screen>
  );
}

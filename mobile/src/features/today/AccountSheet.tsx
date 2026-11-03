// The account sheet from Today's header until Settings arrives (S7): who is signed in, and
// sign-out, which warns first when changes on this phone haven't synced yet, because signing
// out deletes them (prd/08 §4.6, §7).
import React, { useState } from 'react';
import { View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useMe } from '@/api/endpoints';
import { AppText, Button, Sheet } from '@/components';
import { endSession } from '@/features/auth/store';
import { unsyncedChanges } from '@/offline';
import { useTheme } from '@/theme';

export function AccountSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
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
  const close = () => {
    setUnsynced(0);
    onClose();
  };
  return (
    <Sheet visible={visible} title={unsynced > 0 ? t('account.unsyncedTitle') : t('account.title')} onClose={close}>
      {unsynced > 0 ? (
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('account.unsyncedBody', { count: unsynced })}</AppText>
          <Button block label={t('account.stay')} onPress={close} />
          <Button block variant="ghost" label={t('account.signOutAnyway')} onPress={() => void signOut(true)} />
        </View>
      ) : (
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body" color="onSurfaceMuted">
            {name ? t('account.hello', { name }) : t('account.helloAnon')}
          </AppText>
          <Button block variant="secondary" busy={busy} label={t('account.signOut')} onPress={() => void signOut()} />
        </View>
      )}
    </Sheet>
  );
}

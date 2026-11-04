// Delete account (prd/08 §4.6, E2E-8): what is deleted, the 30-day backup window, that it can't
// be undone; a highlighted notice when a store subscription would keep renewing; then the
// password (re-authentication) and "type DELETE" before `DELETE /me`. Afterwards the phone is
// wiped like a sign-out (session, cache, outbox, photos) and the app returns to Welcome.
import React, { useState } from 'react';
import { Linking, Platform, ScrollView, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { ApiError, NetworkError } from '@/api/errors';
import { useMe } from '@/api/endpoints';
import { AppText, Button, Screen, TextField } from '@/components';
import { endSession } from '@/features/auth/store';
import { useTheme } from '@/theme';

import { STORE_SUBSCRIPTIONS, deleteAccount, hasRenewingSubscription } from './service';

export const CONFIRM_WORD = 'DELETE';

export function DeleteAccountScreen() {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const [password, setPassword] = useState('');
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteAccount(password);
      await endSession(queryClient, 'ACCOUNT_DELETED');
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError && (e.code === 'INVALID_CREDENTIALS' || e.code === 'UNAUTHORIZED')) setError(t('deleteAccount.wrongPassword'));
      else if (e instanceof NetworkError) setError(t('auth.error.network'));
      else setError(t('auth.error.generic'));
    }
  };

  const subscription = hasRenewingSubscription(me.data);
  const ready = password.length > 0 && typed.trim() === CONFIRM_WORD;
  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }} keyboardShouldPersistTaps="handled">
        <AppText variant="title" accessibilityRole="header">{t('deleteAccount.title')}</AppText>
        <AppText variant="body">{t('deleteAccount.what')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('deleteAccount.backups')}</AppText>
        {subscription ? (
          <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surfaceRaised,
                         borderLeftWidth: 4, borderLeftColor: colors.warning }}>
            <AppText variant="body">{t('deleteAccount.subscription')}</AppText>
            <Button variant="secondary" label={t('deleteAccount.manage')}
                    onPress={() => void Linking.openURL(Platform.OS === 'ios' ? STORE_SUBSCRIPTIONS.ios : STORE_SUBSCRIPTIONS.android)} />
          </View>
        ) : null}
        <TextField label={t('auth.field.password')} value={password} onChangeText={setPassword} secureTextEntry
                   autoComplete="current-password" textContentType="password" />
        <TextField label={t('deleteAccount.typeToConfirm', { word: CONFIRM_WORD })} value={typed} onChangeText={setTyped}
                   autoCapitalize="characters" autoCorrect={false} />
        {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{error}</AppText> : null}
        <Button block label={t('deleteAccount.submit')} busy={busy} disabled={!ready} onPress={() => void submit()} />
      </ScrollView>
    </Screen>
  );
}

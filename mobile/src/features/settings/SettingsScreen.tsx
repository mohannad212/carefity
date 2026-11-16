// Settings (prd/08 §2-§3), opened from Today's header: the account (name, email), the training
// profile (M5 S7), what the coach remembers (M6 S9), Privacy & consents, Delete account, sign-out and the app
// version. Plan & billing, Notifications, Units and data export arrive with their milestones. Sign-out warns first when changes
// on this phone haven't synced, because signing out deletes them (prd/08 §4.6, §7).
import React, { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import Constants from 'expo-constants';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useConfig, useMe } from '@/api/endpoints';
import { AppText, Button, Icon, Screen, Sheet, TextField } from '@/components';
import { endSession } from '@/features/auth/store';
import type { AppScreenProps } from '@/navigation/types';
import { unsyncedChanges } from '@/offline';
import { useTheme } from '@/theme';

import { updateMe } from './service';

export function SettingsScreen({ navigation }: AppScreenProps<'Settings'>) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const config = useConfig();
  const [name, setName] = useState('');
  const [savingName, setSavingName] = useState(false);
  const [nameError, setNameError] = useState<string | null>(null);
  const [unsynced, setUnsynced] = useState(0);
  const [signingOut, setSigningOut] = useState(false);

  const current = me.data?.user.display_name ?? '';
  useEffect(() => setName(current), [current]);

  const saveName = async () => {
    setSavingName(true);
    setNameError(null);
    try {
      await updateMe(queryClient, { display_name: name.trim() });
    } catch {
      setNameError(t('settings.saveError'));
    } finally {
      setSavingName(false);
    }
  };

  const signOut = async (force = false) => {
    const pending = force ? 0 : await unsyncedChanges();
    if (pending > 0) {
      setUnsynced(pending);
      return;
    }
    setUnsynced(0);
    setSigningOut(true);
    await endSession(queryClient);
  };

  const changed = name.trim().length > 0 && name.trim() !== current;
  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('settings.title')}</AppText>

        <View style={{ gap: spacing.md }}>
          <AppText variant="label" color="onSurfaceMuted" accessibilityRole="header">{t('settings.account')}</AppText>
          <TextField label={t('settings.name')} value={name} onChangeText={setName} error={nameError} maxLength={60}
                     autoCapitalize="words" />
          {changed ? <Button label={t('settings.saveName')} busy={savingName} onPress={() => void saveName()} /> : null}
          {me.data ? (
            <View>
              <AppText variant="label">{t('settings.email')}</AppText>
              <AppText variant="body" color="onSurfaceMuted" selectable>{me.data.user.email}</AppText>
            </View>
          ) : null}
        </View>

        <View style={{ paddingHorizontal: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
          <Row label={t('settings.training')} detail={t('settings.trainingDetail')} onPress={() => navigation.navigate('TrainingProfile')} first />
          <Row label={t('settings.memory')} detail={t('settings.memoryDetail')} onPress={() => navigation.navigate('CoachMemory')} />
          <Row label={t('settings.privacy')} detail={t('settings.privacyDetail')} onPress={() => navigation.navigate('Privacy')} />
          <Row label={t('settings.history')} detail={t('settings.historyDetail')} onPress={() => navigation.navigate('History')} />
        </View>
        <View style={{ paddingHorizontal: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
          <Row label={t('settings.delete')} detail={t('settings.deleteDetail')} onPress={() => navigation.navigate('DeleteAccount')} first danger />
        </View>

        <Button block variant="secondary" busy={signingOut} label={t('account.signOut')} onPress={() => void signOut()} />

        <View style={{ gap: spacing.xs }}>
          <AppText variant="caption" color="onSurfaceMuted">
            {t('settings.version', { version: Constants.expoConfig?.version ?? '' })}
          </AppText>
          {config.data?.support_email ? (
            <AppText variant="caption" color="onSurfaceMuted" selectable>
              {t('settings.support', { email: config.data.support_email })}
            </AppText>
          ) : null}
        </View>
      </ScrollView>

      <Sheet visible={unsynced > 0} title={t('account.unsyncedTitle')} onClose={() => setUnsynced(0)}>
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('account.unsyncedBody', { count: unsynced })}</AppText>
          <Button block label={t('account.stay')} onPress={() => setUnsynced(0)} />
          <Button block variant="ghost" label={t('account.signOutAnyway')} onPress={() => void signOut(true)} />
        </View>
      </Sheet>
    </Screen>
  );
}

function Row({ label, detail, onPress, first = false, danger = false }: {
  label: string; detail: string; onPress: () => void; first?: boolean; danger?: boolean;
}) {
  const { colors, spacing, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={detail}
      onPress={onPress}
      style={({ pressed }) => [styles.row, {
        minHeight: minTouchTarget, paddingVertical: spacing.md, borderColor: colors.border,
        borderTopWidth: first ? 0 : StyleSheet.hairlineWidth, opacity: pressed ? 0.7 : 1, gap: spacing.md,
      }]}
    >
      <View style={styles.flex}>
        <AppText variant="body" color={danger ? 'danger' : 'onSurface'}>{label}</AppText>
        <AppText variant="caption" color="onSurfaceMuted">{detail}</AppText>
      </View>
      <Icon name="chevron" size={18} color="onSurfaceMuted" />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
});

// Settings → What your coach remembers (prd/08 §3, prd/05 C9): every fact the coach saved, each
// with Delete. Deleting asks once, then the fact is gone for the coach too (`DELETE
// /coach/memory/{id}`).
import React, { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { AppText, Button, Screen, Sheet, StateView } from '@/components';
import { type CoachFact, coachApi, coachKeys, useCoachMemory } from '@/features/coach/service';
import { formatDay } from '@/format/dates';
import { useTheme } from '@/theme';

export function MemoryScreen() {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const queryClient = useQueryClient();
  const memory = useCoachMemory();
  const [forgetting, setForgetting] = useState<CoachFact | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  const forget = async () => {
    if (!forgetting) return;
    setBusy(true);
    setError(false);
    try {
      await coachApi.forget(forgetting.id);
      queryClient.setQueryData<CoachFact[]>(coachKeys.memory, (old) => old?.filter((f) => f.id !== forgetting.id));
      setForgetting(null);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  let body: React.ReactNode;
  if (memory.isPending) body = <StateView state={{ kind: 'loading' }} />;
  else if (memory.isError) body = <StateView state={{ kind: 'error', error: memory.error, onRetry: () => void memory.refetch() }} />;
  else if (memory.data.length === 0) body = <StateView state={{ kind: 'empty', title: t('memory.emptyTitle'), body: t('memory.emptyBody') }} />;
  else {
    body = memory.data.map((fact, i) => (
      <View key={fact.id} style={[styles.row, { gap: spacing.md, paddingVertical: spacing.md, borderColor: colors.border,
                                                borderTopWidth: i === 0 ? 0 : StyleSheet.hairlineWidth }]}>
        <View style={styles.flex}>
          <AppText variant="body">{fact.content}</AppText>
          <AppText variant="caption" color="onSurfaceMuted">
            {t('memory.meta', { kind: t(`memory.kinds.${fact.kind}`, { defaultValue: fact.kind }), date: formatDay(fact.created_at.slice(0, 10)) })}
          </AppText>
        </View>
        <Button variant="ghost" label={t('memory.delete')} accessibilityLabel={t('memory.deleteA11y', { fact: fact.content })}
                onPress={() => setForgetting(fact)} />
      </View>
    ));
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('memory.title')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('memory.body')}</AppText>
        <View>{body}</View>
      </ScrollView>
      <Sheet visible={!!forgetting} title={t('memory.confirmTitle')} onClose={() => setForgetting(null)}>
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{t('memory.confirmBody', { fact: forgetting?.content ?? '' })}</AppText>
          {error ? <AppText variant="body" color="danger">{t('memory.error')}</AppText> : null}
          <Button block label={t('memory.confirm')} busy={busy} onPress={() => void forget()} />
          <Button block variant="ghost" label={t('memory.keep')} onPress={() => setForgetting(null)} />
        </View>
      </Sheet>
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  flex: { flex: 1 },
});

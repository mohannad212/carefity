// The Coach tab (prd/08 §3, §4.2): the chat, streamed. The header says it's an AI (C10). The
// list is inverted, newest at the bottom, and pages back with "Load earlier messages". A reply
// shows its status line ("Checking your plan…") and grows delta by delta; its chips sit under
// it. A failed reply keeps "Tap to retry". The free plan's meter sits above the box.
import React, { useEffect, useMemo, useState } from 'react';
import { AppState, FlatList, KeyboardAvoidingView, Linking, Platform, StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useMe } from '@/api/endpoints';
import { AppText, Button, Chips, Screen, Sheet, StateView, TextField } from '@/components';
import type { TabScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { ChipRow } from './ChipRow';
import { type Pending, resume, retry, sendMessage, useCoachChat } from './chat';
import {
  type CoachMessage, type FeedbackKind, type History, type ReportReason, chipsOf, coachApi, coachKeys, messagesLeft,
  messagesOf, useCoachHistory,
} from './service';

const MAX_CHARS = 4000;

type Item =
  | { kind: 'message'; message: CoachMessage }
  | { kind: 'pendingUser'; pending: Pending }
  | { kind: 'pendingReply'; pending: Pending };

export function CoachScreen({ navigation }: TabScreenProps<'Coach'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const insets = useSafeAreaInsets(); // the keyboard view measures from the safe area, not the screen top
  const queryClient = useQueryClient();
  const history = useCoachHistory();
  const pending = useCoachChat((s) => s.pending);
  const [clearing, setClearing] = useState(false);
  const [feedbackFor, setFeedbackFor] = useState<string | null>(null);

  useEffect(() => {
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') void resume(queryClient);
    });
    return () => sub.remove();
  }, [queryClient]);

  const items = useMemo(() => {
    const list: Item[] = messagesOf(history.data).map((message) => ({ kind: 'message', message }));
    if (pending) list.push({ kind: 'pendingUser', pending }, { kind: 'pendingReply', pending });
    return list.reverse(); // the list is inverted: newest first
  }, [history.data, pending]);

  const body = history.isPending ? (
    <StateView state={{ kind: 'loading' }} />
  ) : history.isError && !history.data ? (
    <StateView state={{ kind: 'error', error: history.error, onRetry: () => void history.refetch() }} />
  ) : (
    <FlatList
      testID="coach-messages"
      inverted
      data={items}
      keyExtractor={(item) => (item.kind === 'message' ? item.message.id : `${item.kind}-${item.pending.key}`)}
      renderItem={({ item }) => <Row item={item} onFeedback={setFeedbackFor}
                                     onReview={(proposalId) => navigation.navigate('CoachProposal', { proposalId })} />}
      contentContainerStyle={{ gap: spacing.md, paddingVertical: spacing.md }}
      ListEmptyComponent={<Empty />}
      ListFooterComponent={history.hasNextPage ? (
        <View style={{ alignItems: 'center', paddingVertical: spacing.sm }}>
          <Button variant="ghost" label={t('coach.loadEarlier')} busy={history.isFetchingNextPage}
                  onPress={() => void history.fetchNextPage()} />
        </View>
      ) : undefined}
    />
  );

  return (
    <Screen>
      {/* The view measures itself from the safe area, not the screen top: the offset makes up the
          difference, or the composer stays under the keyboard by the top inset. */}
      <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : undefined}
                            keyboardVerticalOffset={insets.top}>
        <View style={[styles.header, { paddingTop: spacing.md, paddingBottom: spacing.sm, gap: spacing.sm }]}>
          <View style={styles.flex}>
            <AppText variant="title" accessibilityRole="header">{t('coach.title')}</AppText>
            <AppText variant="caption" color="onSurfaceMuted" testID="coach-disclosure">{t('coach.disclosure')}</AppText>
          </View>
          {messagesOf(history.data).length > 0 ? (
            <Button variant="ghost" label={t('coach.clear')} onPress={() => setClearing(true)} />
          ) : null}
        </View>
        <View style={styles.flex}>{body}</View>
        <Notices onPrivacy={() => navigation.navigate('Privacy')} />
        <Composer />
      </KeyboardAvoidingView>
      <LimitSheet />
      <PausedSheet onConfirmAge={() => navigation.navigate('CoachAge')} />
      <ClearSheet visible={clearing} onClose={() => setClearing(false)} />
      <FeedbackSheet messageId={feedbackFor} onClose={() => setFeedbackFor(null)} />
    </Screen>
  );
}

function Empty() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  // Inverted lists flip their children too; this one is turned back the right way up.
  return (
    <View style={[{ gap: spacing.sm, padding: spacing.lg }, styles.upright]}>
      <AppText variant="headline">{t('coach.emptyTitle')}</AppText>
      <AppText variant="body" color="onSurfaceMuted">{t('coach.emptyBody')}</AppText>
    </View>
  );
}

function Row({ item, onFeedback, onReview }: { item: Item; onFeedback: (id: string) => void; onReview: (id: string) => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { spacing } = useTheme();
  if (item.kind === 'pendingUser') {
    const sending = item.pending.phase === 'sending' && !item.pending.userMessage;
    return <Bubble mine text={item.pending.content} caption={sending ? t('coach.sending') : null} />;
  }
  if (item.kind === 'pendingReply') {
    const p = item.pending;
    const waiting = p.phase === 'sending' || (p.phase === 'streaming' && !p.reply);
    const failed = p.phase === 'failed';
    return (
      <View style={{ gap: spacing.xs }}>
        {p.reply || failed ? (
          <Bubble text={p.reply || t('coach.noReply')} muted={!p.reply} live={!failed} />
        ) : null}
        {p.statusLine ? <StatusLine text={p.statusLine} /> : waiting ? <StatusLine text={t('coach.thinking')} /> : null}
        {p.phase === 'recovering' ? <StatusLine text={t('coach.reconnecting')} /> : null}
        <ChipRow chips={chipsOf(p.actions)} onReview={onReview} />
        {failed ? (
          <View style={{ gap: spacing.xs, alignItems: 'flex-start' }}>
            <AppText variant="caption" color="danger" accessibilityLiveRegion="polite">{t(`coach.failed.${p.failure ?? 'generic'}`)}</AppText>
            <Button variant="secondary" label={t('coach.retry')} onPress={() => void retry(queryClient)} />
          </View>
        ) : null}
      </View>
    );
  }
  const m = item.message;
  if (m.role === 'user') return <Bubble mine text={m.content} />;
  if (m.role === 'event') return <StatusLine text={m.content} />;
  return (
    <View style={{ gap: spacing.xs }}>
      <Bubble text={m.content} />
      {m.status === 'failed' ? <AppText variant="caption" color="onSurfaceMuted">{t('coach.cutOff')}</AppText> : null}
      <ChipRow chips={chipsOf(m.actions)} onReview={onReview} />
      {m.status === 'complete' ? (
        <View style={{ alignItems: 'flex-start' }}>
          <Button variant="ghost" label={t('coach.feedback.open')} accessibilityHint={t('coach.feedback.hint')}
                  onPress={() => onFeedback(m.id)} />
        </View>
      ) : null}
    </View>
  );
}

function Bubble({ text, mine = false, caption = null, muted = false, live = false }: {
  text: string; mine?: boolean; caption?: string | null; muted?: boolean; live?: boolean;
}) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  return (
    <View style={[styles.bubble, mine ? styles.mine : styles.theirs, {
      backgroundColor: mine ? colors.accent : colors.surface, borderRadius: radii.md, padding: spacing.md, gap: spacing.xs,
    }]}
          accessible accessibilityLabel={`${mine ? t('coach.you') : t('coach.title')}: ${text}`}
          accessibilityLiveRegion={live ? 'polite' : undefined}>
      <AppText variant="body" color={mine ? 'onAccent' : muted ? 'onSurfaceMuted' : 'onSurface'} selectable>{text}</AppText>
      {caption ? <AppText variant="caption" color={mine ? 'onAccent' : 'onSurfaceMuted'}>{caption}</AppText> : null}
    </View>
  );
}

function StatusLine({ text }: { text: string }) {
  return <AppText variant="caption" color="onSurfaceMuted" accessibilityLiveRegion="polite">{text}</AppText>;
}

function Notices({ onPrivacy }: { onPrivacy: () => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const notice = useCoachChat((s) => s.notice);
  const setNotice = useCoachChat((s) => s.setNotice);
  if (!notice) return null;
  return (
    <View accessibilityLiveRegion="polite"
          style={{ gap: spacing.sm, padding: spacing.md, marginBottom: spacing.sm, borderRadius: radii.md, backgroundColor: colors.surface }}>
      <AppText variant="body">{t(`coach.notice.${notice}`)}</AppText>
      <View style={[styles.header, { gap: spacing.sm }]}>
        {notice === 'consent' ? <Button label={t('coach.openPrivacy')} onPress={onPrivacy} /> : null}
        <Button variant="ghost" label={t('coach.dismiss')} onPress={() => setNotice(null)} />
      </View>
    </View>
  );
}

function Composer() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const draft = useCoachChat((s) => s.draft);
  const setDraft = useCoachChat((s) => s.setDraft);
  const pending = useCoachChat((s) => s.pending);
  const usage = useCoachChat((s) => s.usage);
  const busy = !!pending && pending.phase !== 'failed';
  const free = me.data?.entitlement.tier === 'free';
  const fromMe = me.data?.usage.find((u) => u.feature === 'coach_message');
  const left = free ? messagesLeft(usage ?? fromMe) : null;
  const limit = usage?.limit ?? fromMe?.limit ?? null;
  return (
    <View style={{ gap: spacing.xs, paddingBottom: spacing.sm }}>
      {left != null && limit != null ? (
        <AppText variant="caption" color={left === 0 ? 'danger' : 'onSurfaceMuted'} testID="coach-meter">
          {t('coach.meter', { count: left, limit })}
        </AppText>
      ) : null}
      <View style={[styles.header, { gap: spacing.sm, alignItems: 'flex-end' }]}>
        <View style={styles.flex}>
          <TextField label={t('coach.inputLabel')} labelHidden value={draft} onChangeText={setDraft} multiline maxLength={MAX_CHARS}
                     placeholder={t('coach.placeholder')} />
        </View>
        <Button label={t('coach.send')} disabled={busy || draft.trim().length === 0}
                onPress={() => void sendMessage(queryClient, draft)} />
      </View>
    </View>
  );
}

function LimitSheet() {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const limit = useCoachChat((s) => s.limit);
  const close = useCoachChat((s) => s.closeLimit);
  const time = limit?.resetsAt ? formatTime(limit.resetsAt) : null;
  return (
    <Sheet visible={!!limit} title={t('coach.limit.title')} onClose={close}>
      {limit ? (
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">
            {limit.reason === 'fair_use' ? t('coach.limit.fairUse') : t('coach.limit.daily', { used: limit.used, limit: limit.limit })}
          </AppText>
          {time ? <AppText variant="body" color="onSurfaceMuted">{t('coach.limit.resets', { time })}</AppText> : null}
          <AppText variant="caption" color="onSurfaceMuted">{t('coach.limit.kept')}</AppText>
          <Button block label={t('coach.limit.ok')} onPress={close} />
        </View>
      ) : null}
    </Sheet>
  );
}

/** Coaching is paused by a safety event: resources only, never an upgrade surface (prd/08 §3). */
function PausedSheet({ onConfirmAge }: { onConfirmAge: () => void }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const paused = useCoachChat((s) => s.paused);
  const close = useCoachChat((s) => s.closePaused);
  return (
    <Sheet visible={!!paused} title={t('coach.paused.title')} onClose={close}>
      {paused ? (
        <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
          <AppText variant="body">{paused.confirmAge ? t('coach.paused.ageBody') : t('coach.paused.body')}</AppText>
          {paused.confirmAge ? (
            <Button block label={t('coach.paused.confirmAge')} onPress={() => { close(); onConfirmAge(); }} />
          ) : null}
          {paused.resourcesUrl ? (
            <Button block variant={paused.confirmAge ? 'secondary' : 'primary'} label={t('coach.paused.resources')}
                    onPress={() => void Linking.openURL(paused.resourcesUrl!)} />
          ) : null}
        </View>
      ) : null}
    </Sheet>
  );
}

function ClearSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [kept, setKept] = useState<string | null>(null);
  const clear = async () => {
    setBusy(true);
    setError(false);
    try {
      const out = await coachApi.clear();
      queryClient.setQueryData<History>(coachKeys.messages, (old) =>
        old ? { pages: [{ messages: [], next_before: null, next_after: null }], pageParams: [null] } : old);
      setKept(t('coach.clearSheet.done', {
        facts: t('coach.clearSheet.facts', { count: out.kept.memory_facts }),
        injuries: t('coach.clearSheet.injuries', { count: out.kept.injuries }),
        exclusions: t('coach.clearSheet.exclusions', { count: out.kept.food_exclusions }),
      }));
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };
  const done = () => {
    setKept(null);
    onClose();
  };
  return (
    <Sheet visible={visible} title={t('coach.clearSheet.title')} onClose={done}>
      <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
        {kept ? (
          <>
            <AppText variant="body" accessibilityLiveRegion="polite">{kept}</AppText>
            <Button block label={t('coach.clearSheet.ok')} onPress={done} />
          </>
        ) : (
          <>
            <AppText variant="body">{t('coach.clearSheet.body')}</AppText>
            {error ? <AppText variant="body" color="danger">{t('coach.clearSheet.error')}</AppText> : null}
            <Button block label={t('coach.clearSheet.confirm')} busy={busy} onPress={() => void clear()} />
            <Button block variant="ghost" label={t('coach.clearSheet.cancel')} onPress={done} />
          </>
        )}
      </View>
    </Sheet>
  );
}

const REASONS: readonly ReportReason[] = ['harmful', 'incorrect', 'inappropriate', 'other'];

function FeedbackSheet({ messageId, onClose }: { messageId: string | null; onClose: () => void }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const [reporting, setReporting] = useState(false);
  const [reason, setReason] = useState<ReportReason>('harmful');
  const [note, setNote] = useState('');
  const [state, setState] = useState<'idle' | 'busy' | 'sent' | 'error'>('idle');
  const close = () => {
    setReporting(false);
    setReason('harmful');
    setNote('');
    setState('idle');
    onClose();
  };
  const send = async (kind: FeedbackKind) => {
    if (!messageId) return;
    setState('busy');
    try {
      await coachApi.feedback(messageId, kind === 'report' ? { kind, reason, ...(note.trim() ? { note: note.trim() } : {}) } : { kind });
      setState('sent');
    } catch {
      setState('error');
    }
  };
  return (
    <Sheet visible={!!messageId} title={t('coach.feedback.title')} onClose={close}>
      <View style={{ gap: spacing.md, paddingBottom: spacing.lg }}>
        {state === 'sent' ? (
          <>
            <AppText variant="body" accessibilityLiveRegion="polite">{t('coach.feedback.thanks')}</AppText>
            <Button block label={t('coach.feedback.done')} onPress={close} />
          </>
        ) : reporting ? (
          <>
            <Chips label={t('coach.feedback.reason')} value={reason} onChange={setReason}
                   options={REASONS.map((value) => ({ value, label: t(`coach.feedback.reasons.${value}`) }))} />
            <TextField label={t('coach.feedback.note')} value={note} onChangeText={setNote} maxLength={500} multiline />
            {state === 'error' ? <AppText variant="body" color="danger">{t('coach.feedback.error')}</AppText> : null}
            <Button block label={t('coach.feedback.sendReport')} busy={state === 'busy'} onPress={() => void send('report')} />
          </>
        ) : (
          <>
            {state === 'error' ? <AppText variant="body" color="danger">{t('coach.feedback.error')}</AppText> : null}
            <Button block variant="secondary" label={t('coach.feedback.helpful')} onPress={() => void send('helpful')} />
            <Button block variant="secondary" label={t('coach.feedback.notHelpful')} onPress={() => void send('not_helpful')} />
            <Button block variant="ghost" label={t('coach.feedback.report')} onPress={() => setReporting(true)} />
          </>
        )}
      </View>
    </Sheet>
  );
}

function formatTime(iso: string): string {
  return new Intl.DateTimeFormat(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' }).format(new Date(iso));
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  header: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap' },
  bubble: { maxWidth: '85%' },
  mine: { alignSelf: 'flex-end' },
  theirs: { alignSelf: 'flex-start' },
  upright: { transform: [{ scaleY: -1 }] },
});

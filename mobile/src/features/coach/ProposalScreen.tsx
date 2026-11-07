// The plan proposal review (prd/08 §3): what the coach suggested, why, and Accept or Decline.
// Accepting re-checks the change against the plan as it is now and applies it in place
// (`POST /coach/proposals/{id}/accept`, C3), then the plan and today's targets are read again.
// An accepted change can be undone for 7 days.
import React, { useState } from 'react';
import { ScrollView, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { keys, useActivePlan } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { AppText, Button, Screen, StateView } from '@/components';
import { formatDay, localDate } from '@/format/dates';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { type CoachProposal, coachApi, coachKeys, useProposals } from './service';

export function ProposalScreen({ route }: AppScreenProps<'CoachProposal'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const proposals = useProposals();
  const plan = useActivePlan();
  const proposal = proposals.data?.find((p) => p.id === route.params.proposalId);

  let body: React.ReactNode;
  if (proposals.isPending) body = <StateView state={{ kind: 'loading' }} />;
  else if (proposals.isError) body = <StateView state={{ kind: 'error', error: proposals.error, onRetry: () => void proposals.refetch() }} />;
  else if (!proposal) body = <StateView state={{ kind: 'empty', title: t('coach.proposal.goneTitle'), body: t('coach.proposal.goneBody') }} />;
  else body = <Review proposal={proposal} planTitle={plan.data?.template.title ?? null} />;

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('coach.proposal.title')}</AppText>
        {body}
      </ScrollView>
    </Screen>
  );
}

function Review({ proposal, planTitle }: { proposal: CoachProposal; planTitle: string | null }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<'accept' | 'decline' | 'undo' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const decide = async (decision: 'accept' | 'decline' | 'undo') => {
    setBusy(decision);
    setError(null);
    try {
      const out = await coachApi.decide(proposal.id, decision);
      queryClient.setQueryData<CoachProposal[]>(coachKeys.proposals, (old) => old?.map((p) => (p.id === out.id ? out : p)));
      if (decision !== 'decline') {
        void queryClient.invalidateQueries({ queryKey: keys.activePlan });
        void queryClient.invalidateQueries({ queryKey: keys.day(localDate()) });
      }
    } catch (e) {
      setError(errorText(t, e));
      void queryClient.invalidateQueries({ queryKey: coachKeys.proposals });
    } finally {
      setBusy(null);
    }
  };

  const target = proposal.kind === 'target_change';
  const canUndo = proposal.status === 'accepted' && proposal.undo_until != null && Date.parse(proposal.undo_until) > Date.now();
  return (
    <View style={{ gap: spacing.md }}>
      <View style={{ gap: spacing.sm, padding: spacing.lg, borderRadius: radii.md, backgroundColor: colors.surface }}>
        <AppText variant="label" color="onSurfaceMuted">
          {target ? t('coach.proposal.forTargets') : planTitle ? t('coach.proposal.forPlan', { plan: planTitle }) : t('coach.proposal.forYourPlan')}
        </AppText>
        <AppText variant="headline">{proposal.summary}</AppText>
        {proposal.reason ? <AppText variant="body" color="onSurfaceMuted">{proposal.reason}</AppText> : null}
        <AppText variant="caption" color="onSurfaceMuted" testID="proposal-status">
          {t(`coach.proposal.status.${proposal.status}`)}
          {proposal.status === 'pending' && proposal.expires_at ? ` · ${t('coach.proposal.expires', { date: formatDay(proposal.expires_at.slice(0, 10)) })}` : ''}
        </AppText>
      </View>
      {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{error}</AppText> : null}
      {proposal.status === 'pending' ? (
        <>
          <Button block label={t('coach.proposal.accept')} busy={busy === 'accept'} disabled={busy !== null} onPress={() => void decide('accept')} />
          <Button block variant="secondary" label={t('coach.proposal.decline')} busy={busy === 'decline'} disabled={busy !== null}
                  onPress={() => void decide('decline')} />
        </>
      ) : canUndo ? (
        <Button block variant="secondary" label={t('coach.proposal.undo')} busy={busy === 'undo'} onPress={() => void decide('undo')} />
      ) : null}
    </View>
  );
}

function errorText(t: (key: string) => string, error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'PROPOSAL_NOT_PENDING') return t('coach.proposal.error.notPending');
    if (error.code === 'PLAN_VALIDATION_FAILED') return t('coach.proposal.error.noLongerFits');
    if (error.code === 'UNDO_NOT_AVAILABLE') return t('coach.proposal.error.undo');
  }
  return t('coach.proposal.error.generic');
}

// The chips under a reply (prd/08 §4.2): "Saved: left knee (mild) · Undo" for a write the coach
// made (undoable for 5 minutes, `POST /coach/undo`), and "Proposed: … · Review" for a change it
// suggested, which opens the proposal review. A chip says what happened in words, never by
// colour alone.
import React, { useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { keys } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { AppText, Button } from '@/components';
import { useTheme } from '@/theme';

import { type Chip, coachApi, coachKeys } from './service';

export function ChipRow({ chips, onReview }: { chips: Chip[]; onReview: (proposalId: string) => void }) {
  const { spacing } = useTheme();
  if (chips.length === 0) return null;
  return (
    <View style={{ gap: spacing.xs }}>
      {chips.map((chip) => (
        <ChipView key={chip.kind === 'proposed' ? chip.proposalId : chip.id} chip={chip} onReview={onReview} />
      ))}
    </View>
  );
}

type UndoState = 'idle' | 'busy' | 'undone' | 'expired' | 'error';

function ChipView({ chip, onReview }: { chip: Chip; onReview: (proposalId: string) => void }) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const queryClient = useQueryClient();
  const [state, setState] = useState<UndoState>('idle');

  const undo = async () => {
    if (chip.kind !== 'saved') return;
    setState('busy');
    try {
      await coachApi.undo(chip.type, chip.id);
      setState('undone');
      void queryClient.invalidateQueries({ queryKey: chip.type === 'memory_saved' ? coachKeys.memory : keys.me });
    } catch (error) {
      setState(error instanceof ApiError && error.code === 'UNDO_NOT_AVAILABLE' ? 'expired' : 'error');
    }
  };

  const open = chip.kind === 'saved' && (chip.undoUntil == null || Date.parse(chip.undoUntil) > Date.now());
  const label = chip.kind === 'proposed' ? t('coach.chip.proposed', { summary: chip.summary }) : chip.summary;
  const outcome = state === 'undone' ? t('coach.chip.undone') : state === 'expired' || (chip.kind === 'saved' && !open)
    ? t('coach.chip.expired') : state === 'error' ? t('coach.chip.undoError') : null;

  return (
    <View style={[styles.chip, { gap: spacing.sm, paddingHorizontal: spacing.md, paddingVertical: spacing.xs,
                                 borderRadius: radii.md, borderWidth: StyleSheet.hairlineWidth, borderColor: colors.border }]}>
      <View style={styles.flex}>
        <AppText variant="label" style={state === 'undone' ? styles.struck : undefined}>{label}</AppText>
        {outcome ? <AppText variant="caption" color="onSurfaceMuted" accessibilityLiveRegion="polite">{outcome}</AppText> : null}
      </View>
      {chip.kind === 'proposed' ? (
        <Button variant="ghost" label={t('coach.chip.review')} accessibilityLabel={t('coach.chip.reviewA11y', { summary: chip.summary })}
                onPress={() => onReview(chip.proposalId)} />
      ) : chip.kind === 'saved' && open && (state === 'idle' || state === 'busy' || state === 'error') ? (
        <Button variant="ghost" label={t('coach.chip.undo')} busy={state === 'busy'}
                accessibilityLabel={t('coach.chip.undoA11y', { summary: chip.summary })} onPress={() => void undo()} />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  chip: { flexDirection: 'row', alignItems: 'center', alignSelf: 'flex-start', maxWidth: '100%' },
  flex: { flexShrink: 1 },
  struck: { textDecorationLine: 'line-through' },
});

// One macro against its target (prd/08 §9). Colour is never the only signal: the name and the
// grams are always printed, and screen readers hear "Protein, 82 of 140 grams". Without a
// target only the grams are shown. Over the target the bar is full and the grams say so.
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { formatInt } from '@/format/numbers';
import { useTheme } from '@/theme';

import { AppText } from './AppText';

export type Macro = 'protein' | 'carbs' | 'fat';

export interface MacroBarProps {
  macro: Macro;
  grams: number;
  target: number | null;
}

export function MacroBar({ macro, grams, target }: MacroBarProps) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const name = t(`macro.${macro}`);
  const hasTarget = target != null && target > 0;
  const fraction = hasTarget ? Math.min(Math.max(grams / target, 0), 1) : 0;
  const label = hasTarget
    ? t('macro.a11yOfTarget', { name, grams: formatInt(grams), target: formatInt(target) })
    : t('macro.a11yGrams', { name, grams: formatInt(grams) });

  return (
    <View
      accessible
      accessibilityRole={hasTarget ? 'progressbar' : 'text'}
      accessibilityLabel={label}
      accessibilityValue={hasTarget ? { min: 0, max: Math.round(target), now: Math.round(grams) } : undefined}
      style={{ gap: spacing.xs }}
    >
      <View style={styles.row}>
        <View style={[styles.name, { gap: spacing.xs + 2 }]}>
          <View style={[styles.dot, { backgroundColor: colors[macro], borderRadius: radii.pill }]} />
          <AppText variant="caption" color="onSurfaceMuted">
            {name}
          </AppText>
        </View>
        <AppText variant="caption" numeric>
          {hasTarget ? t('macro.ofTarget', { grams: formatInt(grams), target: formatInt(target) }) : t('macro.grams', { grams: formatInt(grams) })}
        </AppText>
      </View>
      {hasTarget ? (
        <View style={[styles.track, { backgroundColor: colors.track, borderRadius: radii.pill }]}>
          <View
            testID={`macro-fill-${macro}`}
            style={[styles.fill, { width: `${fraction * 100}%`, backgroundColor: colors[macro], borderRadius: radii.pill }]}
          />
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', justifyContent: 'space-between', flexWrap: 'wrap', columnGap: 8 },
  name: { flexDirection: 'row', alignItems: 'center' },
  dot: { width: 8, height: 8 },
  track: { height: 6, overflow: 'hidden' },
  fill: { height: 6 },
});

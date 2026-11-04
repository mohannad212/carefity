// A number set with − and + (prd/08 §4.3: reps, load and RIR in the session). Big targets for
// sweaty hands at the gym. As with `RangeSlider`, screen readers get the value as an
// "adjustable" (swipe up or down) and the two buttons as "Less …" / "More …". `null` is
// allowed when the value is optional (RIR).
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { useTheme } from '@/theme';

import { AppText } from './AppText';

export interface StepperProps {
  label: string;
  value: number | null;
  onChange: (value: number | null) => void;
  step: number;
  min: number;
  max: number;
  /** How the value is written ("62.5 kg"); also what screen readers hear. */
  format?: (value: number) => string;
  /** Shown when the value is null; the first + then starts from `start`. */
  emptyText?: string;
  start?: number;
}

const round = (n: number) => Math.round(n * 100) / 100;

export function Stepper({ label, value, onChange, step, min, max, format = String, emptyText, start }: StepperProps) {
  const { t } = useTranslation();
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const shown = value == null ? (emptyText ?? '–') : format(value);
  const down = () => {
    if (value == null) return;
    const next = round(value - step);
    onChange(next < min ? (emptyText ? null : min) : next);
  };
  const up = () => onChange(value == null ? (start ?? min) : Math.min(max, round(value + step)));
  const canDown = value != null && (value > min || !!emptyText);
  const canUp = value == null || value < max;
  const button = (sign: '−' | '+', onPress: () => void, enabled: boolean, a11y: string) => (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={a11y}
      accessibilityState={{ disabled: !enabled }}
      disabled={!enabled}
      onPress={onPress}
      style={({ pressed }) => [styles.button, {
        width: minTouchTarget + spacing.sm, height: minTouchTarget + spacing.sm, borderRadius: radii.md,
        backgroundColor: colors.surfaceRaised, opacity: enabled ? (pressed ? 0.7 : 1) : 0.4,
      }]}
    >
      <AppText variant="headline" importantForAccessibility="no" accessibilityElementsHidden>{sign}</AppText>
    </Pressable>
  );
  return (
    <View style={{ gap: spacing.xs }}>
      <AppText variant="caption" color="onSurfaceMuted" importantForAccessibility="no" accessibilityElementsHidden>{label}</AppText>
      <View style={[styles.row, { gap: spacing.sm }]}>
        {button('−', down, canDown, t('slider.decrease', { label }))}
        <View
          accessible
          accessibilityRole="adjustable"
          accessibilityLabel={label}
          accessibilityValue={{ text: shown }}
          accessibilityActions={[{ name: 'increment' }, { name: 'decrement' }]}
          onAccessibilityAction={(e) => (e.nativeEvent.actionName === 'increment' ? up() : down())}
        >
          <AppText variant="headline" numeric style={styles.value}>{shown}</AppText>
        </View>
        {button('+', up, canUp, t('slider.increase', { label }))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  button: { alignItems: 'center', justifyContent: 'center' },
  value: { minWidth: 72, textAlign: 'center' },
});

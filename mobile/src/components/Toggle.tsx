// An on/off setting as a full-width row (Settings → Privacy): the label, what it does, and a
// switch. The whole row is the target (at least 44 pt) and screen readers hear one "switch"
// with its state, not a row and a separate switch.
import React from 'react';
import { Pressable, StyleSheet, Switch, View } from 'react-native';

import { useTheme } from '@/theme';

import { AppText } from './AppText';

export interface ToggleProps {
  label: string;
  detail?: string;
  value: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
}

export function Toggle({ label, detail, value, onChange, disabled = false }: ToggleProps) {
  const { colors, spacing, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="switch"
      accessibilityLabel={label}
      accessibilityHint={detail}
      accessibilityState={{ checked: value, disabled }}
      disabled={disabled}
      onPress={() => onChange(!value)}
      style={({ pressed }) => [styles.row, { minHeight: minTouchTarget, paddingVertical: spacing.sm, gap: spacing.md,
                                             opacity: disabled ? 0.5 : pressed ? 0.8 : 1 }]}
    >
      <View style={styles.text}>
        <AppText variant="body">{label}</AppText>
        {detail ? <AppText variant="caption" color="onSurfaceMuted">{detail}</AppText> : null}
      </View>
      <Switch
        value={value}
        disabled={disabled}
        onValueChange={onChange}
        trackColor={{ true: colors.accent, false: colors.track }}
        thumbColor={colors.surface}
        importantForAccessibility="no-hide-descendants"
        accessibilityElementsHidden
        pointerEvents="none" // the row is the target; the switch only shows the state
      />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  text: { flex: 1 },
});

// A checkbox row: the box and its text are one 44 pt target, announced as checked or not. Used
// for consents, so it is never pre-checked by the component (prd/08 §9 bans pre-checked
// purchases; consent must be an active choice, prd/12 L2).
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';

import { useTheme } from '@/theme';

import { AppText } from './AppText';

export interface CheckboxProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  /** A second line, e.g. what the consent allows. */
  detail?: string;
  invalid?: boolean;
}

export function Checkbox({ checked, onChange, label, detail, invalid = false }: CheckboxProps) {
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const edge = invalid && !checked ? colors.danger : checked ? colors.accent : colors.onSurfaceMuted;
  return (
    <Pressable
      accessibilityRole="checkbox"
      accessibilityState={{ checked }}
      accessibilityLabel={detail ? `${label}. ${detail}` : label}
      onPress={() => onChange(!checked)}
      style={({ pressed }) => [styles.row, { minHeight: minTouchTarget, gap: spacing.md, paddingVertical: spacing.sm, opacity: pressed ? 0.7 : 1 }]}
    >
      <View style={[styles.box, { borderRadius: radii.sm - 2, borderColor: edge, backgroundColor: checked ? colors.accent : 'transparent' }]}>
        {checked ? <View style={[styles.tick, { borderColor: colors.onAccent }]} /> : null}
      </View>
      <View style={styles.text}>
        <AppText variant="body">{label}</AppText>
        {detail ? (
          <AppText variant="caption" color="onSurfaceMuted">
            {detail}
          </AppText>
        ) : null}
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-start' },
  box: { width: 24, height: 24, borderWidth: 2, alignItems: 'center', justifyContent: 'center', marginTop: 1 },
  // A tick drawn from two borders of a rotated box, so no icon font is needed.
  tick: { width: 7, height: 12, borderRightWidth: 2.5, borderBottomWidth: 2.5, transform: [{ rotate: '45deg' }], marginTop: -2 },
  text: { flex: 1, gap: 2 },
});

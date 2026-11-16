// The one button. Primary is the accent fill (one per screen), secondary is an outline, ghost
// is text only. `tone="danger"` colours the label for an action that removes something. Always at least 44 pt tall; presses scale to 0.98; a busy button keeps its
// width and tells screen readers it is busy.
import React from 'react';
import { ActivityIndicator, Pressable, StyleSheet, View, type PressableProps } from 'react-native';

import { useTheme } from '@/theme';

import { AppText } from './AppText';
import { Icon, type IconName } from './Icon';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost';

export interface ButtonProps extends Omit<PressableProps, 'children' | 'style'> {
  label: string;
  variant?: ButtonVariant;
  busy?: boolean;
  /** Stretch to the container's width. */
  block?: boolean;
  /** For an action that deletes or removes: the label (not the fill) turns the danger colour. */
  tone?: 'default' | 'danger';
  /** An icon before the label. */
  icon?: IconName;
}

export function Button({ label, variant = 'primary', busy = false, block = false, tone = 'default', icon, disabled, ...rest }: ButtonProps) {
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const inactive = disabled || busy;
  const fg = variant === 'primary' ? 'onAccent' : tone === 'danger' ? 'danger' : 'onSurface';
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: !!inactive, busy }}
      disabled={inactive}
      {...rest}
      style={({ pressed }) => [
        styles.base,
        {
          minHeight: minTouchTarget,
          minWidth: minTouchTarget,
          paddingHorizontal: variant === 'ghost' ? spacing.md : spacing.xl,
          borderRadius: radii.md,
          alignSelf: block ? 'stretch' : 'flex-start',
          opacity: disabled ? 0.5 : 1,
          transform: [{ scale: pressed && !inactive ? 0.98 : 1 }],
        },
        variant === 'primary' && { backgroundColor: colors.accent },
        variant === 'secondary' && { borderWidth: StyleSheet.hairlineWidth * 2, borderColor: colors.border },
      ]}
    >
      <View style={styles.row}>
        {busy ? <ActivityIndicator color={colors[fg]} style={{ marginRight: spacing.sm }} /> : null}
        {icon && !busy ? <View style={{ marginRight: spacing.sm }}><Icon name={icon} size={18} color={fg} /></View> : null}
        <AppText variant="label" color={fg} style={styles.center}>
          {label}
        </AppText>
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  base: { alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row', alignItems: 'center', paddingVertical: 10 },
  center: { textAlign: 'center' },
});

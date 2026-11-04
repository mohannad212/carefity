// A single choice from a few short options, as wrapping chips (the meal type on the review
// screen). The same look and rules as `CookingMethodPicker`: 44 pt targets, radio semantics.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';

import { useTheme } from '@/theme';

import { AppText } from './AppText';

export interface ChipsProps<T extends string> {
  label: string;
  options: readonly { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}

export function Chips<T extends string>({ label, options, value, onChange }: ChipsProps<T>) {
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  return (
    <View accessibilityRole="radiogroup" accessibilityLabel={label} style={[styles.wrap, { gap: spacing.sm }]}>
      {options.map((o) => {
        const checked = o.value === value;
        return (
          <Pressable
            key={o.value}
            accessibilityRole="radio"
            accessibilityState={{ checked }}
            accessibilityLabel={o.label}
            onPress={() => onChange(o.value)}
            style={({ pressed }) => [styles.chip, {
              minHeight: minTouchTarget, paddingHorizontal: spacing.lg, borderRadius: radii.pill,
              backgroundColor: checked ? colors.accent : 'transparent',
              borderColor: checked ? colors.accent : colors.border,
              transform: [{ scale: pressed ? 0.97 : 1 }],
            }]}
          >
            <AppText variant="label" color={checked ? 'onAccent' : 'onSurface'}>
              {o.label}
            </AppText>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { flexDirection: 'row', flexWrap: 'wrap' },
  chip: { borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
});

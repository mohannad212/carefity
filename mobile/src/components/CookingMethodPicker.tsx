// How the food was cooked (prd/03, prd/08 §4.1). It changes the numbers a lot (fried vs grilled
// chicken), so it is one tap, as wrapping chips. Only the methods the API allows for this food
// are offered (`RecognitionItem.cooking_methods`), in the order it gives them.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import type { components } from '@/types/api.gen';
import { useTheme } from '@/theme';

import { AppText } from './AppText';

export type CookingMethod = components['schemas']['PreviewItemIn']['cooking_method'];

const KNOWN: readonly CookingMethod[] = ['none', 'raw', 'grilled', 'fried', 'baked', 'boiled', 'steamed', 'roasted', 'sauteed'];

export function isCookingMethod(value: string): value is CookingMethod {
  return (KNOWN as readonly string[]).includes(value);
}

export interface CookingMethodPickerProps {
  /** The methods allowed for this food; unknown values from a newer server are skipped. */
  methods: readonly string[];
  value: CookingMethod;
  onChange: (method: CookingMethod) => void;
}

export function CookingMethodPicker({ methods, value, onChange }: CookingMethodPickerProps) {
  const { t } = useTranslation();
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const offered = methods.filter(isCookingMethod);
  return (
    <View accessibilityRole="radiogroup" accessibilityLabel={t('cooking.label')} style={[styles.wrap, { gap: spacing.sm }]}>
      {offered.map((m) => {
        const checked = m === value;
        return (
          <Pressable
            key={m}
            accessibilityRole="radio"
            accessibilityState={{ checked }}
            accessibilityLabel={t(`cooking.${m}`)}
            onPress={() => onChange(m)}
            style={({ pressed }) => [styles.chip, {
              minHeight: minTouchTarget, paddingHorizontal: spacing.lg, borderRadius: radii.pill,
              backgroundColor: checked ? colors.accent : 'transparent',
              borderColor: checked ? colors.accent : colors.border,
              transform: [{ scale: pressed ? 0.97 : 1 }],
            }]}
          >
            <AppText variant="label" color={checked ? 'onAccent' : 'onSurface'}>
              {t(`cooking.${m}`)}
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

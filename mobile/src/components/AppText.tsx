// All text in the app goes through this: a type-scale variant, a semantic colour, and the
// font-scale rule (system text size up to 200%, prd/08 §8). `numeric` switches to Geist Mono
// so kcal, grams and sets line up in columns.
import React from 'react';
import { Text, type TextProps } from 'react-native';

import { type SemanticColors, type TypeVariant, useTheme } from '@/theme';

export interface AppTextProps extends TextProps {
  variant?: TypeVariant;
  color?: keyof SemanticColors;
  numeric?: boolean;
}

export function AppText({ variant = 'body', color = 'onSurface', numeric = false, style, ...rest }: AppTextProps) {
  const { type, colors, fonts, maxFontScale } = useTheme();
  const base = type[variant];
  const family = numeric ? (base.fontFamily === fonts.regular ? fonts.mono : fonts.monoMedium) : base.fontFamily;
  return (
    <Text
      allowFontScaling
      maxFontSizeMultiplier={maxFontScale}
      {...rest}
      style={[base, { fontFamily: family, color: colors[color] }, style]}
    />
  );
}

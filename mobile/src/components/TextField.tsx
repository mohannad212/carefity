// A labelled text input (prd/08 §8): the label sits above the field (never a placeholder as the
// label), help text below it, and an error in its place when there is one, announced to screen
// readers. Secure fields get a Show / Hide button (44 pt).
import React, { forwardRef, useState } from 'react';
import { Pressable, StyleSheet, TextInput, View, type TextInputProps } from 'react-native';
import { useTranslation } from 'react-i18next';

import { useTheme } from '@/theme';

import { AppText } from './AppText';

/** What a `ref` on a TextField points at, for moving focus to the next field. */
export type TextFieldRef = React.ComponentRef<typeof TextInput>;

export interface TextFieldProps extends Omit<TextInputProps, 'style'> {
  label: string;
  help?: string;
  error?: string | null;
  /** Mark the field wrong when the message is shown elsewhere (e.g. one message for a group). */
  invalid?: boolean;
  /** Keep the label for screen readers only, where the context already says it (a chat box). */
  labelHidden?: boolean;
}

export const TextField = forwardRef<TextFieldRef, TextFieldProps>(function TextField(
  { label, help, error, invalid = false, labelHidden = false, secureTextEntry, ...rest },
  ref,
) {
  const { t } = useTranslation();
  const { colors, radii, spacing, type, minTouchTarget, maxFontScale } = useTheme();
  const [focused, setFocused] = useState(false);
  const [hidden, setHidden] = useState(true);
  const wrong = invalid || !!error;
  const border = wrong ? colors.danger : focused ? colors.accent : colors.border;

  return (
    <View style={{ gap: spacing.xs }}>
      {labelHidden ? null : <AppText variant="label">{label}</AppText>}
      <View style={[styles.box, { borderColor: border, borderRadius: radii.sm, backgroundColor: colors.surface, minHeight: minTouchTarget + 4 }]}>
        <TextInput
          ref={ref}
          accessibilityLabel={label}
          accessibilityHint={error ?? help}
          aria-invalid={wrong}
          placeholderTextColor={colors.onSurfaceMuted}
          maxFontSizeMultiplier={maxFontScale}
          secureTextEntry={secureTextEntry && hidden}
          {...rest}
          onFocus={(e) => { setFocused(true); rest.onFocus?.(e); }}
          onBlur={(e) => { setFocused(false); rest.onBlur?.(e); }}
          style={[type.body, styles.input, { color: colors.onSurface, paddingHorizontal: spacing.md }]}
        />
        {secureTextEntry ? (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={hidden ? t('field.showPassword') : t('field.hidePassword')}
            onPress={() => setHidden(!hidden)}
            style={[styles.toggle, { minWidth: minTouchTarget, minHeight: minTouchTarget, paddingHorizontal: spacing.md }]}
          >
            <AppText variant="label" color="accent">
              {hidden ? t('field.show') : t('field.hide')}
            </AppText>
          </Pressable>
        ) : null}
      </View>
      {error ? (
        <AppText variant="caption" color="danger" accessibilityLiveRegion="polite" accessibilityRole="alert">
          {error}
        </AppText>
      ) : help ? (
        <AppText variant="caption" color="onSurfaceMuted">
          {help}
        </AppText>
      ) : null}
    </View>
  );
});

const styles = StyleSheet.create({
  box: { flexDirection: 'row', alignItems: 'center', borderWidth: 1 },
  input: { flex: 1, paddingVertical: 10 },
  toggle: { alignItems: 'center', justifyContent: 'center' },
});

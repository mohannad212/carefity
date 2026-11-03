// "Which food is this?" after a photo (prd/08 §4.1, prd/03): the model's candidates as a radio
// list, best first, each with its confidence printed (not just shown as a bar), and a last row
// that opens food search when none is right. Rows are full width and at least 44 pt tall.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import type { components } from '@/types/api.gen';
import { useTheme } from '@/theme';

import { AppText } from './AppText';

export type Candidate = components['schemas']['Candidate'];

export interface FoodClassPickerProps {
  candidates: Candidate[];
  selected: string | null;
  onSelect: (label: string) => void;
  onSearch: () => void;
  /** How many candidates to list before "Something else". */
  limit?: number;
}

export function FoodClassPicker({ candidates, selected, onSelect, onSearch, limit = 3 }: FoodClassPickerProps) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const shown = [...candidates].sort((a, b) => b.confidence - a.confidence).slice(0, limit);
  return (
    <View accessibilityRole="radiogroup" accessibilityLabel={t('foodPicker.label')}>
      {shown.map((c, i) => {
        const checked = c.label === selected;
        const percent = Math.round(c.confidence * 100);
        return (
          <Pressable
            key={c.label}
            accessibilityRole="radio"
            accessibilityState={{ checked }}
            accessibilityLabel={t('foodPicker.a11yOption', { name: c.display_name, percent })}
            onPress={() => onSelect(c.label)}
            style={({ pressed }) => [styles.row, {
              paddingVertical: spacing.md, gap: spacing.md,
              borderTopWidth: i === 0 ? 0 : StyleSheet.hairlineWidth, borderColor: colors.border,
              opacity: pressed ? 0.7 : 1,
            }]}
          >
            <Radio checked={checked} />
            <AppText variant="body" style={styles.name}>
              {c.display_name}
            </AppText>
            <AppText variant="label" color="onSurfaceMuted" numeric>
              {t('foodPicker.percent', { percent })}
            </AppText>
          </Pressable>
        );
      })}
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('foodPicker.somethingElse')}
        onPress={onSearch}
        style={({ pressed }) => [styles.row, {
          paddingVertical: spacing.md, gap: spacing.md, borderTopWidth: StyleSheet.hairlineWidth,
          borderColor: colors.border, opacity: pressed ? 0.7 : 1,
        }]}
      >
        <AppText variant="label" color="accent">
          {t('foodPicker.somethingElse')}
        </AppText>
      </Pressable>
    </View>
  );
}

export function Radio({ checked }: { checked: boolean }) {
  const { colors, radii } = useTheme();
  return (
    <View style={[styles.radio, { borderRadius: radii.pill, borderColor: checked ? colors.accent : colors.onSurfaceMuted }]}>
      {checked ? <View style={[styles.dot, { borderRadius: radii.pill, backgroundColor: colors.accent }]} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', minHeight: 44 },
  name: { flex: 1 },
  radio: { width: 22, height: 22, borderWidth: 2, alignItems: 'center', justifyContent: 'center' },
  dot: { width: 10, height: 10 },
});

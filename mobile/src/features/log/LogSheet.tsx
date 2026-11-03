// The `+ Log` sheet (prd/08 §2). Photo comes first: it is the core loop's first tap. Barcode,
// Quick add, Weight and Start workout join it with their own steps.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { useTranslation } from 'react-i18next';

import { AppText, Sheet } from '@/components';
import { useTheme } from '@/theme';

import { useLog } from './store';

export function LogSheet() {
  const { t } = useTranslation();
  const navigation = useNavigation();
  const open = useLog((s) => s.sheetOpen);
  const setOpen = useLog((s) => s.setSheetOpen);
  const go = (route: 'Camera' | 'FoodSearch') => {
    setOpen(false);
    navigation.navigate(route);
  };
  return (
    <Sheet visible={open} title={t('log.sheetTitle')} onClose={() => setOpen(false)}>
      <View>
        <Option label={t('log.photo')} detail={t('log.photoDetail')} onPress={() => go('Camera')} first />
        <Option label={t('log.search')} detail={t('log.searchDetail')} onPress={() => go('FoodSearch')} />
      </View>
    </Sheet>
  );
}

function Option({ label, detail, onPress, first = false }: { label: string; detail: string; onPress: () => void; first?: boolean }) {
  const { colors, spacing, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={detail}
      onPress={onPress}
      style={({ pressed }) => [styles.option, {
        minHeight: minTouchTarget + spacing.lg, paddingVertical: spacing.md, borderColor: colors.border,
        borderTopWidth: first ? 0 : StyleSheet.hairlineWidth, opacity: pressed ? 0.7 : 1,
      }]}
    >
      <AppText variant="headline">{label}</AppText>
      <AppText variant="caption" color="onSurfaceMuted">{detail}</AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  option: { justifyContent: 'center' },
});

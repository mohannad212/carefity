// The `+ Log` sheet (prd/08 §2). Photo comes first: it is the core loop's first tap. Barcode
// shows while the server's `barcode` switch is on. Quick add waits for a backend decision (a
// meal item needs a food), Weight and Start workout for their milestones.
import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { useTranslation } from 'react-i18next';

import { useConfig } from '@/api/endpoints';
import { AppText, Sheet } from '@/components';
import { useTheme } from '@/theme';

import { useLog } from './store';

export function LogSheet() {
  const { t } = useTranslation();
  const navigation = useNavigation();
  const open = useLog((s) => s.sheetOpen);
  const setOpen = useLog((s) => s.setSheetOpen);
  const config = useConfig();
  const barcode = config.data?.features.barcode !== false;
  const go = (route: 'Camera' | 'Barcode' | 'FoodSearch') => {
    setOpen(false);
    navigation.navigate(route);
  };
  return (
    <Sheet visible={open} title={t('log.sheetTitle')} onClose={() => setOpen(false)}>
      <View>
        <Option label={t('log.photo')} detail={t('log.photoDetail')} onPress={() => go('Camera')} testID="log-photo" first />
        {barcode ? <Option label={t('log.barcodeOption')} detail={t('log.barcodeDetail')} onPress={() => go('Barcode')} testID="log-barcode" /> : null}
        <Option label={t('log.search')} detail={t('log.searchDetail')} onPress={() => go('FoodSearch')} testID="log-search" />
      </View>
    </Sheet>
  );
}

function Option({ label, detail, onPress, testID, first = false }: {
  label: string; detail: string; onPress: () => void; testID: string; first?: boolean;
}) {
  const { colors, spacing, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={detail}
      testID={testID}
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

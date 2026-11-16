// The `+ Log` sheet (prd/08 §2). Photo comes first: it is the core loop's first tap. Barcode
// shows while the server's `barcode` switch is on. Quick add waits for a backend decision (a
// meal item needs a food), Weight and Start workout for their milestones.
import React from 'react';
import { Alert, Pressable, StyleSheet, View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { useTranslation } from 'react-i18next';

import { useConfig } from '@/api/endpoints';
import { AppText, Sheet, Icon, type IconName } from '@/components';
import { useTheme } from '@/theme';

import { pickMealPhoto } from './pickPhoto';
import { useLog } from './store';

const SHEET_CLOSE_MS = 400;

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
  // iOS won't present the picker while the sheet's modal is still sliding away, so it waits
  // for the close animation first.
  const pick = () => {
    setOpen(false);
    setTimeout(() => {
      pickMealPhoto()
        .then((photoId) => { if (photoId) navigation.navigate('Review', { draftId: photoId, photoId }); })
        .catch(() => Alert.alert(t('log.camera.libraryError')));
    }, SHEET_CLOSE_MS);
  };
  return (
    <Sheet visible={open} title={t('log.sheetTitle')} onClose={() => setOpen(false)}>
      <View>
        <Option label={t('log.photo')} detail={t('log.photoDetail')} onPress={() => go('Camera')} testID="log-photo" icon="camera" first />
        <Option label={t('log.library')} detail={t('log.libraryDetail')} onPress={pick} testID="log-library" icon="image" />
        {barcode ? <Option label={t('log.barcodeOption')} detail={t('log.barcodeDetail')} onPress={() => go('Barcode')} testID="log-barcode" icon="barcode" /> : null}
        <Option label={t('log.search')} detail={t('log.searchDetail')} onPress={() => go('FoodSearch')} testID="log-search" icon="search" />
      </View>
    </Sheet>
  );
}

function Option({ label, detail, onPress, testID, icon, first = false }: {
  label: string; detail: string; onPress: () => void; testID: string; icon: IconName; first?: boolean;
}) {
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={detail}
      testID={testID}
      onPress={onPress}
      style={({ pressed }) => [styles.option, {
        minHeight: minTouchTarget + spacing.lg, paddingVertical: spacing.md, borderColor: colors.border,
        borderTopWidth: first ? 0 : StyleSheet.hairlineWidth, opacity: pressed ? 0.7 : 1, gap: spacing.md,
      }]}
    >
      <View style={[styles.tile, { borderRadius: radii.md, backgroundColor: colors.surfaceRaised }]}>
        <Icon name={icon} size={22} color="accent" />
      </View>
      <View style={styles.flex}>
        <AppText variant="headline">{label}</AppText>
        <AppText variant="caption" color="onSurfaceMuted">{detail}</AppText>
      </View>
      <Icon name="chevron" size={18} color="onSurfaceMuted" />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  option: { flexDirection: 'row', alignItems: 'center' },
  tile: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  flex: { flex: 1 },
});

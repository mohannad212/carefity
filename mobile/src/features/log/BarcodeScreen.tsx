// Barcode (prd/08 §3, E2E-9): scan a product, or type its number (for screen-reader users, a
// worn label, or no camera access). A known product opens the review with its serving size;
// an unknown one, or no connection, offers search instead. One lookup at a time: the camera
// keeps reporting the same code while it stays in view.
import React, { useRef, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { useTranslation } from 'react-i18next';

import { track } from '@/analytics/posthog';
import { newId } from '@/api/ids';
import { AppText, Button, Screen, TextField } from '@/components';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { type BarcodeOutcome, lookupBarcode } from './barcode';
import { draftFromFood } from './draft';
import { useLog } from './store';

const TYPES = ['ean13', 'ean8', 'upc_a', 'upc_e', 'itf14'] as const;

export function BarcodeScreen({ navigation }: AppScreenProps<'Barcode'>) {
  const { t } = useTranslation();
  const { colors, radii, spacing } = useTheme();
  const [permission, requestPermission] = useCameraPermissions();
  const [typed, setTyped] = useState('');
  const [outcome, setOutcome] = useState<BarcodeOutcome | null>(null);
  const [busy, setBusy] = useState(false);
  const looking = useRef(false);
  const put = useLog((s) => s.put);

  const look = async (code: string) => {
    if (looking.current) return;
    looking.current = true;
    setBusy(true);
    const result = await lookupBarcode(code);
    if (result.kind === 'found' || result.kind === 'notFound') track('barcode_scanned', { found: result.kind === 'found' });
    if (result.kind === 'found') {
      const { food } = result;
      const draft = draftFromFood(
        { id: food.id, name: food.brand ? t('log.barcode.named', { name: food.name, brand: food.brand }) : food.name,
          lastQuantityG: food.default_serving_g, attribution: food.attribution },
        () => newId(), new Date(), 'barcode',
      );
      put(draft);
      navigation.replace('Review', { draftId: draft.id });
      return;
    }
    setOutcome(result);
    setBusy(false);
    // A miss pauses scanning until the user acts, so the same code isn't looked up again and again.
  };

  const scanning = permission?.granted && !busy && outcome == null;
  return (
    <Screen style={{ paddingTop: spacing.lg, gap: spacing.md }}>
      <AppText variant="title" accessibilityRole="header">{t('log.barcode.title')}</AppText>
      {permission?.granted ? (
        <View style={[styles.camera, { borderRadius: radii.md, backgroundColor: colors.surface }]}>
          <CameraView
            style={StyleSheet.absoluteFill}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: [...TYPES] }}
            onBarcodeScanned={scanning ? (scan) => void look(scan.data) : undefined}
          />
        </View>
      ) : permission ? (
        <View style={{ gap: spacing.sm }}>
          <AppText variant="body" color="onSurfaceMuted">
            {permission.canAskAgain ? t('log.barcode.permission') : t('log.camera.denied')}
          </AppText>
          {permission.canAskAgain ? (
            <Button variant="secondary" label={t('log.camera.allow')} onPress={() => void requestPermission()} />
          ) : null}
        </View>
      ) : null}

      {outcome ? <Outcome outcome={outcome} /> : null}
      {outcome ? (
        <View style={[styles.row, { gap: spacing.sm }]}>
          <Button variant="secondary" label={t('log.barcode.again')} onPress={() => {
            looking.current = false;
            setOutcome(null);
          }} />
          <Button variant="ghost" label={t('log.review.searchInstead')} onPress={() => navigation.replace('FoodSearch')} />
        </View>
      ) : null}

      <TextField testID="barcode-input" label={t('log.barcode.type')} value={typed} onChangeText={setTyped} keyboardType="number-pad"
                 returnKeyType="search" onSubmitEditing={() => void look(typed)} />
      <Button block testID="barcode-lookup" label={t('log.barcode.lookUp')} busy={busy} disabled={typed.trim().length === 0}
              onPress={() => {
                looking.current = false;
                void look(typed);
              }} />
    </Screen>
  );
}

function Outcome({ outcome }: { outcome: BarcodeOutcome }) {
  const { t } = useTranslation();
  const key = outcome.kind === 'found' ? null : outcome.kind;
  if (!key) return null;
  return (
    <AppText variant="body" accessibilityLiveRegion="polite" color={key === 'error' ? 'danger' : 'onSurface'}>
      {t(`log.barcode.${key}`)}
    </AppText>
  );
}

const styles = StyleSheet.create({
  camera: { height: 240, overflow: 'hidden' },
  row: { flexDirection: 'row', flexWrap: 'wrap' },
});

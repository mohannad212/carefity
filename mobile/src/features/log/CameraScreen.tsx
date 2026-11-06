// The meal camera (prd/08 §4.1, tap 2). The shutter keeps the photo on the phone and goes
// straight to the review, which shows the result as soon as recognition answers, or says the
// photo waits for a connection. Depth tiers (LiDAR, ARCore) need the native capture module of
// a later milestone; until then every photo is monocular.
//
// Camera permission is asked here, in context, with what it's for (prd/08 U12's rule applied to
// the camera); a refusal explains how to turn it on and never blocks the rest of the app.
import React, { useRef, useState } from 'react';
import { Linking, Pressable, StyleSheet, View } from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { useTranslation } from 'react-i18next';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { AppText, Button, Screen } from '@/components';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { pickMealPhoto } from './pickPhoto';
import { capturePhoto } from './service';

export function CameraScreen({ navigation }: AppScreenProps<'Camera'>) {
  const { t } = useTranslation();
  const { colors, spacing, radii } = useTheme();
  const insets = useSafeAreaInsets();
  const [permission, requestPermission] = useCameraPermissions();
  const camera = useRef<CameraView>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<'camera' | 'library' | null>(null);

  // A meal already photographed (pickPhoto.ts); works even when camera access is refused.
  const pickFromLibrary = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const photoId = await pickMealPhoto();
      if (!photoId) {
        setBusy(false);
        return;
      }
      navigation.replace('Review', { draftId: photoId, photoId });
    } catch {
      setError('library');
      setBusy(false);
    }
  };

  const libraryButton = (
    <Button block variant="ghost" label={t('log.camera.library')} testID="log-library"
            disabled={busy} onPress={() => void pickFromLibrary()} />
  );

  if (!permission) return <Screen />; // reading the permission
  if (!permission.granted) {
    return (
      <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
        <AppText variant="title" accessibilityRole="header">{t('log.camera.permissionTitle')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">
          {permission.canAskAgain ? t('log.camera.permissionBody') : t('log.camera.denied')}
        </AppText>
        {permission.canAskAgain ? (
          <Button block label={t('log.camera.allow')} onPress={() => void requestPermission()} />
        ) : (
          <Button block label={t('log.camera.openSettings')} onPress={() => void Linking.openSettings()} />
        )}
        {libraryButton}
        {error === 'library' && (
          <AppText variant="caption" color="warning">{t('log.camera.libraryError')}</AppText>
        )}
        <Button block variant="ghost" label={t('log.camera.close')} onPress={() => navigation.goBack()} />
      </Screen>
    );
  }

  const shoot = async () => {
    if (busy || !camera.current) return;
    setBusy(true);
    setError(null);
    try {
      const picture = await camera.current.takePictureAsync({ quality: 1, shutterSound: false });
      const photoId = await capturePhoto({ uri: picture.uri, width: picture.width, height: picture.height });
      navigation.replace('Review', { draftId: photoId, photoId });
    } catch {
      setError('camera');
      setBusy(false);
    }
  };

  return (
    <View style={[styles.fill, { backgroundColor: colors.background }]}>
      <CameraView ref={camera} style={styles.fill} facing="back" />
      <View style={[styles.top, { paddingTop: insets.top + spacing.sm, paddingHorizontal: spacing.lg }]}>
        <View style={{ backgroundColor: colors.surface, borderRadius: radii.md }}>
          <Button variant="ghost" label={t('log.camera.close')} onPress={() => navigation.goBack()} />
        </View>
      </View>
      <View style={[styles.bottom, { paddingBottom: insets.bottom + spacing.xl, gap: spacing.md }]}>
        <View style={{ backgroundColor: colors.surface, borderRadius: radii.md, padding: spacing.sm, marginHorizontal: spacing.lg }}>
          <AppText variant="caption" style={styles.center} color={error ? 'warning' : 'onSurface'}>
            {error === 'camera' ? t('log.camera.error')
              : error === 'library' ? t('log.camera.libraryError') : t('log.camera.hint')}
          </AppText>
        </View>
        <View style={styles.row}>
        <View style={styles.side} />
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={t('log.camera.shutter')}
          testID="log-shutter"
          accessibilityState={{ busy, disabled: busy }}
          disabled={busy}
          onPress={() => void shoot()}
          style={({ pressed }) => [styles.shutter, {
            borderColor: colors.surface, backgroundColor: busy ? colors.track : colors.accent,
            transform: [{ scale: pressed ? 0.94 : 1 }],
          }]}
        />
        <View style={styles.side}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={t('log.camera.library')}
            testID="log-library"
            disabled={busy}
            onPress={() => void pickFromLibrary()}
            style={({ pressed }) => [styles.library, {
              backgroundColor: colors.surface, borderRadius: radii.md, opacity: pressed || busy ? 0.7 : 1,
            }]}
          >
            <AppText variant="caption" style={styles.center} color="onSurface">{t('log.camera.library')}</AppText>
          </Pressable>
        </View>
        </View>
      </View>
    </View>
  );
}

const SHUTTER = 76;

const styles = StyleSheet.create({
  fill: { flex: 1 },
  top: { position: 'absolute', top: 0, left: 0, right: 0, flexDirection: 'row' },
  bottom: { position: 'absolute', bottom: 0, left: 0, right: 0, alignItems: 'center' },
  center: { textAlign: 'center' },
  row: { flexDirection: 'row', alignItems: 'center', alignSelf: 'stretch' },
  side: { flex: 1, alignItems: 'center' },
  library: { paddingVertical: 10, paddingHorizontal: 12, minHeight: 44, justifyContent: 'center' },
  shutter: { width: SHUTTER, height: SHUTTER, borderRadius: SHUTTER / 2, borderWidth: 5 },
});

// An exercise's demo: its two frames (start and end position) crossfading in a loop, which reads
// as a simple video of the movement. With "Reduce motion" on, the two frames sit side by side
// instead. `media_key` is `fedb/<id>` (free-exercise-db photos, public domain) or `wger/<id>`
// (a wger.de drawing split in two, CC BY-SA 4.0, so it carries a credit line); the backend
// serves the frames (`GET /v1/exercise-media/<key>/{0,1}.jpg`). An exercise with no key shows
// nothing, and a frame that fails to load (offline, first time) hides the demo rather than
// showing a hole.
import React, { useEffect, useRef, useState } from 'react';
import { Animated, Image, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { API_URL } from '@/api/client';
import { AppText } from '@/components';
import { useReducedMotion } from '@/components/motion';
import { useTheme } from '@/theme';

/** How long each frame holds, and how long the fade between them takes. */
const HOLD_MS = 900;
const FADE_MS = 350;

/** The URL of one frame, or null when the exercise has no demo. */
export function demoFrameUrl(mediaKey: string | null | undefined, frame: 0 | 1): string | null {
  if (!mediaKey?.startsWith('fedb/') && !mediaKey?.startsWith('wger/')) return null;
  return `${API_URL.replace(/\/$/, '')}/v1/exercise-media/${mediaKey}/${frame}.jpg`;
}

export function ExerciseDemo({ mediaKey, name }: { mediaKey: string | null | undefined; name: string }) {
  const { colors, radii, spacing } = useTheme();
  const { t } = useTranslation();
  const reduced = useReducedMotion();
  const [failed, setFailed] = useState(false);
  const fade = useRef(new Animated.Value(0)).current;
  const start = demoFrameUrl(mediaKey, 0);
  const end = demoFrameUrl(mediaKey, 1);

  useEffect(() => {
    if (reduced || !start) return undefined;
    const loop = Animated.loop(Animated.sequence([
      Animated.delay(HOLD_MS),
      Animated.timing(fade, { toValue: 1, duration: FADE_MS, useNativeDriver: true }),
      Animated.delay(HOLD_MS),
      Animated.timing(fade, { toValue: 0, duration: FADE_MS, useNativeDriver: true }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [reduced, start, fade]);

  if (!start || !end || failed) return null;
  const frame = { borderRadius: radii.md, backgroundColor: colors.surfaceRaised };
  const onError = () => setFailed(true);
  const credit = mediaKey?.startsWith('wger/') ? (
    <AppText variant="caption" color="onSurfaceMuted" style={{ marginTop: spacing.xs }}>
      {t('workout.demoCreditWger')}
    </AppText>
  ) : null;

  if (reduced) {
    return (
      <View>
        <View style={[styles.row, { gap: spacing.sm }]} accessible accessibilityRole="image"
              accessibilityLabel={name}>
          <Image source={{ uri: start }} style={[styles.half, frame]} resizeMode="cover" onError={onError} />
          <Image source={{ uri: end }} style={[styles.half, frame]} resizeMode="cover" onError={onError} />
        </View>
        {credit}
      </View>
    );
  }
  return (
    <View>
      <View style={[styles.full, frame, { overflow: 'hidden' }]} accessible accessibilityRole="image"
            accessibilityLabel={name} testID="exercise-demo">
        <Image source={{ uri: start }} style={StyleSheet.absoluteFill} resizeMode="cover" onError={onError} />
        <Animated.Image source={{ uri: end }} style={[StyleSheet.absoluteFill, { opacity: fade }]}
                        resizeMode="cover" onError={onError} />
      </View>
      {credit}
    </View>
  );
}

/** A small still of the start frame, for lists; `fallback` when the exercise has no demo. */
export function ExerciseThumb({ mediaKey, size, fallback = null }: {
  mediaKey: string | null | undefined; size: number; fallback?: React.ReactNode;
}) {
  const { colors, radii } = useTheme();
  const [failed, setFailed] = useState(false);
  const uri = demoFrameUrl(mediaKey, 0);
  if (!uri || failed) return <>{fallback}</>;
  return (
    <Image source={{ uri }} onError={() => setFailed(true)} resizeMode="cover" accessibilityIgnoresInvertColors
           style={{ width: size, height: size, borderRadius: radii.md, backgroundColor: colors.surfaceRaised }} />
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row' },
  // The frames are 3:2 (free-exercise-db 600×400 after shrinking; wger frames padded to 600×400).
  full: { width: '100%', aspectRatio: 3 / 2 },
  half: { flex: 1, aspectRatio: 3 / 2 },
});

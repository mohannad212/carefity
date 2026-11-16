// An exercise's demo: its two frames (start and end position, from free-exercise-db) crossfading
// in a loop, which reads as a simple video of the movement. With "Reduce motion" on, the two
// frames sit side by side instead. `media_key` is `fedb/<id>`; the backend serves the frames
// (`GET /v1/exercise-media/fedb/<id>/{0,1}.jpg`). An exercise with no key shows nothing, and a
// frame that fails to load (offline, first time) hides the demo rather than showing a hole.
import React, { useEffect, useRef, useState } from 'react';
import { Animated, Image, StyleSheet, View } from 'react-native';

import { API_URL } from '@/api/client';
import { useReducedMotion } from '@/components/motion';
import { useTheme } from '@/theme';

/** How long each frame holds, and how long the fade between them takes. */
const HOLD_MS = 900;
const FADE_MS = 350;

/** The URL of one frame, or null when the exercise has no demo. */
export function demoFrameUrl(mediaKey: string | null | undefined, frame: 0 | 1): string | null {
  if (!mediaKey?.startsWith('fedb/')) return null;
  return `${API_URL.replace(/\/$/, '')}/v1/exercise-media/${mediaKey}/${frame}.jpg`;
}

export function ExerciseDemo({ mediaKey, name }: { mediaKey: string | null | undefined; name: string }) {
  const { colors, radii, spacing } = useTheme();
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

  if (reduced) {
    return (
      <View style={[styles.row, { gap: spacing.sm }]} accessible accessibilityRole="image"
            accessibilityLabel={name}>
        <Image source={{ uri: start }} style={[styles.half, frame]} resizeMode="cover" onError={onError} />
        <Image source={{ uri: end }} style={[styles.half, frame]} resizeMode="cover" onError={onError} />
      </View>
    );
  }
  return (
    <View style={[styles.full, frame, { overflow: 'hidden' }]} accessible accessibilityRole="image"
          accessibilityLabel={name} testID="exercise-demo">
      <Image source={{ uri: start }} style={StyleSheet.absoluteFill} resizeMode="cover" onError={onError} />
      <Animated.Image source={{ uri: end }} style={[StyleSheet.absoluteFill, { opacity: fade }]} resizeMode="cover"
                      onError={onError} />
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
  // The frames are 850×567 (3:2).
  full: { width: '100%', aspectRatio: 3 / 2 },
  half: { flex: 1, aspectRatio: 3 / 2 },
});

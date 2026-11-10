// Development only: a bare test bench for the body-capture native module (M7 S6b), so the module
// can be tried on a real phone before the Progress tab's capture screen exists (S7). It shows the
// live preview, runs every frame through the shared checks and state machine (capture.ts), and
// prints what they decide. Not the S7 screen: no ghost overlay, no sounds, no upload.
import { useCameraPermissions } from 'expo-camera';
import { requireNativeView } from 'expo';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { AppText, Button } from '@/components';
import {
  bodyCapture, initial, shutter, step, type CaptureState, type LiveFrame, type View as PoseView,
} from '@/features/progress/capture';
import { useTheme } from '@/theme';

const Preview = requireNativeView('BodyCapture');
const VIEWS: PoseView[] = ['front', 'side', 'back'];

type Photo = { uri: string; width: number; height: number };

export function CaptureLab({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const [permission, requestPermission] = useCameraPermissions();
  const [view, setView] = useState<PoseView>('front');
  const [state, setState] = useState<CaptureState>(initial);
  const [frame, setFrame] = useState<LiveFrame | null>(null);
  const [fps, setFps] = useState(0);
  const [photo, setPhoto] = useState<Photo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stateRef = useRef(state);
  const viewRef = useRef(view);
  const stamps = useRef<number[]>([]);
  // once: bodyCapture() builds a new wrapper each call, and a new one in the effect's deps
  // restarted the camera on every frame (auto-exposure reset, ~5 fps)
  const module = useMemo(bodyCapture, []);

  viewRef.current = view;

  const take = async () => {
    try {
      setPhoto(await module!.capture());
    } catch (e) {
      setError(String(e));
    }
  };

  useEffect(() => {
    if (!module || !permission?.granted || photo) return undefined;
    let live = true;
    const sub = module.addFrameListener((f) => {
      if (!live) return;
      const now = Date.now();
      stamps.current = [...stamps.current.filter((s) => now - s < 1000), now];
      setFps(stamps.current.length);
      setFrame(f);
      const next = step(stateRef.current, f, viewRef.current, now);
      stateRef.current = next.state;
      setState(next.state);
      if (next.events.some((e) => e.type === 'capture')) void take();
    });
    module.start({ fps: 10 }).catch((e) => setError(String(e)));
    return () => {
      live = false;
      sub.remove();
      void module.stop();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- restart only when these change
  }, [module, permission?.granted, photo]);

  const again = () => {
    stateRef.current = initial();
    setState(initial());
    setPhoto(null);
    setError(null);
  };

  if (!module) {
    return <Message text="The BodyCapture native module is not in this build (Expo Go or web)." onClose={onClose} />;
  }
  if (!permission?.granted) {
    return (
      <View style={[styles.fill, styles.center, { gap: spacing.md, backgroundColor: colors.background }]}>
        <AppText>{'Camera permission is needed.'}</AppText>
        <Button label="Allow camera" onPress={() => void requestPermission()} />
        <Button variant="secondary" label="Close" onPress={onClose} />
      </View>
    );
  }

  if (photo) {
    return (
      <View style={[styles.fill, { backgroundColor: colors.background, padding: spacing.lg, gap: spacing.md }]}>
        <Image source={{ uri: photo.uri }} style={{ flex: 1 }} resizeMode="contain" />
        <AppText variant="caption">{`${photo.width}×${photo.height}  ${photo.uri.split('/').pop()}`}</AppText>
        <Button block label="Again" onPress={again} />
        <Button block variant="secondary" label="Close" onPress={onClose} />
      </View>
    );
  }

  const hint = state.verdict
    ? t(`capture.hint.${state.verdict.check}`)
    : state.phase === 'countdown'
      ? t('capture.countdown', { seconds: 3 - state.beeped + 1 })
      : t('capture.holdStill');
  const pose = frame?.poses[0];
  const visible = pose ? pose.filter((l) => l[2] > 0.5).length : 0;

  return (
    <View style={[styles.fill, { backgroundColor: colors.background }]}>
      <Preview style={styles.fill} />
      <View style={[styles.panel, { backgroundColor: colors.surface, padding: spacing.lg, gap: spacing.sm }]}>
        <AppText variant="title">{hint}</AppText>
        <AppText variant="caption" numeric>
          {[
            `js ${fps} fps  camera ${fmt(frame?.diag?.cameraFps)}  native ${fmt(frame?.diag?.emitFps)}  frame ${frame?.width ?? 0}×${frame?.height ?? 0}  detect ${fmt(frame?.diag?.detectMs)} ms`,
            frame?.diag ? `buffer ${frame.diag.format ?? '?'}  centre [${(frame.diag.centre ?? []).join(',')}]  luma ${fmt(frame.diag.lumaMin)}–${fmt(frame.diag.lumaMax)} mean ${fmt(frame.diag.lumaMean)}` : 'buffer –',
            frame?.diag ? `iso ${fmt(frame.diag.iso)}  exposure ${fmt(frame.diag.exposureMs)} ms  bias ${fmt(frame.diag.bias)}${frame.diag.lowLight ? '  low-light' : ''}` : 'camera –',
            `people ${frame?.poses.length ?? 0}`,
            `visible ${visible}/33`,
            `pitch ${fmt(frame?.pitchDeg)}°  roll ${fmt(frame?.rollDeg)}°`,
            frame?.light ? `light person ${fmt(frame.light.person)} bg ${fmt(frame.light.background)}` : 'light –',
            `phase ${state.phase}${state.verdict ? `  (${state.verdict.reason}/${state.verdict.check})` : ''}`,
          ].join('\n')}
        </AppText>
        {frame?.error ? <AppText variant="caption" color="danger">{`native: ${frame.error}`}</AppText> : null}
        {error ? <AppText variant="caption" color="danger">{error}</AppText> : null}
        <View style={[styles.row, { gap: spacing.sm }]}>
          {VIEWS.map((v) => (
            <Button key={v} variant={v === view ? 'primary' : 'secondary'} label={v} onPress={() => { setView(v); again(); }} />
          ))}
        </View>
        <View style={[styles.row, { gap: spacing.sm }]}>
          <Button label={t('capture.shutter')} onPress={() => {
            const next = shutter(stateRef.current);
            stateRef.current = next.state;
            setState(next.state);
            void take();
          }} />
          <Button variant="secondary" label="Close" onPress={onClose} />
        </View>
      </View>
    </View>
  );
}

function Message({ text, onClose }: { text: string; onClose: () => void }) {
  const { colors, spacing } = useTheme();
  return (
    <View style={[styles.fill, styles.center, { gap: spacing.md, backgroundColor: colors.background, padding: spacing.lg }]}>
      <AppText>{text}</AppText>
      <Button label="Close" onPress={onClose} />
    </View>
  );
}

const fmt = (n: number | undefined) => (n === undefined ? '–' : n.toFixed(Math.abs(n) < 10 ? 2 : 0));

const styles = StyleSheet.create({
  fill: { flex: 1 },
  center: { alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row', flexWrap: 'wrap' },
  panel: { position: 'absolute', left: 0, right: 0, bottom: 0, paddingBottom: 40, opacity: 0.9 },
});

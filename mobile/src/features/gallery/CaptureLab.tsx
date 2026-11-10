// Development only: a test bench for the body-capture native module (M7 S6b, prd/07 B5 and §4.2
// as amended 2026-11-10), so the flow can be tried on a real phone before the Progress tab's
// screen exists (S7): framing with the level indicator, the self-timer or the shutter, then the
// instant check of the taken photo. Not the S7 screen: no ghost, no sounds, no upload.
import { useCameraPermissions } from 'expo-camera';
import { requireNativeView } from 'expo';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { AppText, Button } from '@/components';
import {
  type Analysis, type Level, LIMITS, type Shot, TIMER_S, TIMER_SHORT_S, type Timer, type Verdict,
  type View as PoseView, bodyCapture, checkShot, remaining, startTimer, tick,
} from '@/features/progress/capture';
import { useTheme } from '@/theme';

const Preview = requireNativeView('BodyCapture');
const VIEWS: PoseView[] = ['front', 'side', 'back'];
const INSTRUCTIONS: Record<PoseView, string> = {
  front: 'Face the camera, arms slightly away from your sides, feet hip-width apart.',
  side: 'Turn fully to the side, arms hanging slightly in front of you.',
  back: 'Turn your back to the camera, arms slightly away, feet hip-width apart.',
};

type Result = { shot: Shot; analysis: Analysis & { analyzeMs?: number }; verdict: Verdict; totalMs: number };

export function CaptureLab({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const { colors, spacing } = useTheme();
  const [permission, requestPermission] = useCameraPermissions();
  const module = useMemo(bodyCapture, []);
  const [view, setView] = useState<PoseView>('front');
  const [level, setLevel] = useState<Level | null>(null);
  const [timer, setTimer] = useState<Timer | null>(null);
  const [now, setNow] = useState(Date.now());
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timerRef = useRef<Timer | null>(null);
  const viewRef = useRef(view);
  viewRef.current = view;

  const live = !!module && !!permission?.granted && !result;

  useEffect(() => {
    if (!live || !module) return undefined;
    const sub = module.addLevelListener(setLevel);
    module.start({ fps: 5 }).catch((e) => setError(String(e)));
    return () => {
      sub.remove();
      void module.stop();
    };
  }, [live, module]);

  const shoot = async () => {
    if (!module) return;
    const firedAt = Date.now();
    setChecking(true);
    setError(null);
    try {
      const shot = await module.capture();
      const analysis = await module.analyzePhoto(shot.uri);
      const verdict = checkShot(analysis, shot, viewRef.current);
      setResult({ shot, analysis, verdict, totalMs: Date.now() - firedAt });
    } catch (e) {
      setError(String(e));
    } finally {
      setChecking(false);
    }
  };

  // the self-timer: tick every 100 ms while it runs
  useEffect(() => {
    if (!timer) return undefined;
    const id = setInterval(() => {
      const at = Date.now();
      setNow(at);
      const current = timerRef.current;
      if (!current) return;
      const out = tick(current, at);
      timerRef.current = out.timer;
      if (out.events.some((e) => e.type === 'shoot')) {
        timerRef.current = null;
        setTimer(null);
        void shoot();
      }
    }, 100);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- restarts only with a new timer
  }, [timer]);

  const begin = (seconds: number) => {
    const started = startTimer(seconds, Date.now());
    timerRef.current = started;
    setNow(Date.now());
    setTimer(started);
  };
  const cancel = () => {
    timerRef.current = null;
    setTimer(null);
  };
  const retake = () => {
    setResult(null);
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

  if (result) {
    const { shot, analysis, verdict, totalMs } = result;
    return (
      <View style={[styles.fill, { backgroundColor: colors.background, padding: spacing.lg, gap: spacing.sm }]}>
        <Image source={{ uri: shot.uri }} style={{ flex: 1 }} resizeMode="contain" />
        <AppText variant="title" color={verdict ? 'danger' : 'success'}>
          {verdict ? t(`capture.hint.${verdict.check}`) : t('capture.passed')}
        </AppText>
        <AppText variant="caption" numeric>
          {[
            `verdict in ${totalMs} ms (analysis ${fmt(analysis.analyzeMs)} ms)`,
            `tilt at shot: pitch ${fmt(shot.pitchDeg)}°  roll ${fmt(shot.rollDeg)}°`,
            `people ${analysis.poses.length}  visible ${visibleCount(analysis)}/33`,
            analysis.light ? `light person ${fmt(analysis.light.person)} bg ${fmt(analysis.light.background)}` : 'light –',
            verdict ? `${verdict.reason}/${verdict.check}` : 'all checks passed',
            analysis.error ? `native: ${analysis.error}` : '',
          ].filter(Boolean).join('\n')}
        </AppText>
        <View style={[styles.row, { gap: spacing.sm }]}>
          <Button label={t('capture.retake')} onPress={retake} />
          {verdict ? <Button variant="secondary" label={t('capture.useAnyway')} onPress={retake} /> : null}
          <Button variant="secondary" label="Close" onPress={onClose} />
        </View>
      </View>
    );
  }

  const pitch = level?.pitchDeg;
  const roll = level?.rollDeg;
  const levelOk = pitch !== undefined && roll !== undefined
    && Math.abs(pitch) <= LIMITS.tiltDeg && Math.abs(roll) <= LIMITS.tiltDeg;

  return (
    <View style={[styles.fill, { backgroundColor: colors.background }]}>
      <Preview style={styles.fill} />
      {timer ? (
        <View style={[styles.overlay, styles.center]} pointerEvents="none">
          <AppText variant="display" numeric>{t('capture.timer', { seconds: remaining(timer, now) })}</AppText>
        </View>
      ) : null}
      <View style={[styles.panel, { backgroundColor: colors.surface, padding: spacing.lg, gap: spacing.sm }]}>
        <AppText variant="body">{INSTRUCTIONS[view]}</AppText>
        <AppText variant="title" color={levelOk ? 'success' : 'warning'} numeric>
          {`${levelOk ? '●' : '○'} ${t('capture.level')}  ${fmt(pitch)}° / ${fmt(roll)}°`}
        </AppText>
        <AppText variant="caption" numeric>
          {level?.diag
            ? `camera ${fmt(level.diag.cameraFps)} fps  iso ${fmt(level.diag.iso)}  exposure ${fmt(level.diag.exposureMs)} ms  bias ${fmt(level.diag.bias)}`
            : 'camera –'}
        </AppText>
        {checking ? <AppText>{t('capture.checking')}</AppText> : null}
        {error ? <AppText variant="caption" color="danger">{error}</AppText> : null}
        <View style={[styles.row, { gap: spacing.sm }]}>
          {VIEWS.map((v) => (
            <Button key={v} variant={v === view ? 'primary' : 'secondary'} label={v} onPress={() => setView(v)} />
          ))}
        </View>
        <View style={[styles.row, { gap: spacing.sm }]}>
          {timer ? (
            <Button variant="secondary" label="Cancel timer" onPress={cancel} />
          ) : (
            <>
              <Button label={t('capture.timerStart', { seconds: TIMER_S })} onPress={() => begin(TIMER_S)} disabled={checking} />
              <Button variant="secondary" label={`${TIMER_SHORT_S} s`} onPress={() => begin(TIMER_SHORT_S)} disabled={checking} />
              <Button variant="secondary" label={t('capture.shutter')} onPress={() => void shoot()} disabled={checking} />
            </>
          )}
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

const visibleCount = (a: Analysis) => (a.poses[0] ? a.poses[0].filter((l) => l[2] > 0.5).length : 0);
const fmt = (n: number | undefined) => (n === undefined ? '–' : n.toFixed(Math.abs(n) < 10 ? 1 : 0));

const styles = StyleSheet.create({
  fill: { flex: 1 },
  center: { alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row', flexWrap: 'wrap' },
  overlay: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0 },
  panel: { position: 'absolute', left: 0, right: 0, bottom: 0, paddingBottom: 40, opacity: 0.92 },
});

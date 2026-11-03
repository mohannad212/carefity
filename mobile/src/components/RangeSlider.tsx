// Picking an amount on a range (prd/08 §9), first used for portions: the model's likely range is
// a shaded band on the track and the thumb starts at its point estimate. Three ways to set it,
// so no one is locked out: drag or tap the track, the − / + steppers (44 pt each), or the
// screen reader's adjust gesture (role "adjustable", increment / decrement).
import React, { useCallback, useRef, useState } from 'react';
import { PanResponder, Pressable, StyleSheet, View, type LayoutChangeEvent } from 'react-native';
import { useTranslation } from 'react-i18next';

import { useTheme } from '@/theme';

import { AppText } from './AppText';

export interface RangeSliderProps {
  label: string;
  min: number;
  max: number;
  value: number;
  step?: number;
  /** The likely range, shaded on the track. */
  band?: { from: number; to: number };
  onChange: (value: number) => void;
  /** The value as shown and read out, e.g. "180 g". */
  format: (value: number) => string;
}

const THUMB = 28;

export function clampToStep(raw: number, min: number, max: number, step: number): number {
  const snapped = Math.round((raw - min) / step) * step + min;
  return Math.min(max, Math.max(min, Number(snapped.toFixed(6))));
}

/** The value under a point `x` along a track `width` wide. */
export function valueAt(x: number, width: number, min: number, max: number, step: number): number {
  return clampToStep(min + (Math.min(Math.max(x, 0), width) / width) * (max - min), min, max, step);
}

export function RangeSlider({ label, min, max, value, step = 5, band, onChange, format }: RangeSliderProps) {
  const { t } = useTranslation();
  const { colors, radii, spacing, minTouchTarget } = useTheme();
  const [width, setWidth] = useState(0);
  const span = Math.max(max - min, step);
  const ratio = (v: number) => (Math.min(max, Math.max(min, v)) - min) / span;

  // Touches are placed by `pageX` minus the track's left edge on screen. (`locationX` is relative
  // to whichever child is under the finger, so it jumps when the thumb passes underneath.)
  const track = useRef<React.ComponentRef<typeof View>>(null);
  const trackLeft = useRef(0);
  const measure = useCallback(() => track.current?.measureInWindow((left) => { trackLeft.current = left; }), []);
  // The responder reads the latest props through a ref, so it is created once.
  const latest = useRef({ width, min, max, step, onChange, value });
  latest.current = { width, min, max, step, onChange, value };
  const setFromPageX = useCallback((pageX: number) => {
    const s = latest.current;
    if (s.width <= 0) return;
    const next = valueAt(pageX - trackLeft.current, s.width, s.min, s.max, s.step);
    if (next !== s.value) {
      latest.current.value = next;
      s.onChange(next);
    }
  }, []);
  const responder = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponder: () => true,
      onPanResponderTerminationRequest: () => false,
      onPanResponderGrant: (e) => {
        measure();
        setFromPageX(e.nativeEvent.pageX);
      },
      onPanResponderMove: (e) => setFromPageX(e.nativeEvent.pageX),
    }),
  ).current;

  const nudge = (direction: 1 | -1) => onChange(clampToStep(value + direction * step, min, max, step));
  const onLayout = (e: LayoutChangeEvent) => {
    setWidth(e.nativeEvent.layout.width);
    measure();
  };
  const x = ratio(value) * width;

  return (
    <View style={{ gap: spacing.sm }}>
      <View style={styles.header}>
        <AppText variant="label" color="onSurfaceMuted">
          {label}
        </AppText>
        <AppText variant="headline" numeric>
          {format(value)}
        </AppText>
      </View>
      <View style={[styles.row, { gap: spacing.sm }]}>
        <Stepper sign="−" a11y={t('slider.decrease', { label })} onPress={() => nudge(-1)} disabled={value <= min} />
        <View
          ref={track}
          testID="slider-track"
          accessible
          accessibilityRole="adjustable"
          accessibilityLabel={label}
          accessibilityValue={{ min, max, now: value, text: format(value) }}
          accessibilityActions={[{ name: 'increment' }, { name: 'decrement' }]}
          onAccessibilityAction={(e) => nudge(e.nativeEvent.actionName === 'increment' ? 1 : -1)}
          onLayout={onLayout}
          style={[styles.track, { minHeight: minTouchTarget }]}
          {...responder.panHandlers}
        >
          <View pointerEvents="none" style={[styles.rail, { backgroundColor: colors.track, borderRadius: radii.pill }]} />
          {band && width > 0 ? (
            <View
              pointerEvents="none"
              testID="slider-band"
              style={[styles.segment, {
                left: ratio(band.from) * width,
                width: Math.max((ratio(band.to) - ratio(band.from)) * width, 2),
                backgroundColor: colors.accent,
                opacity: 0.28,
                borderRadius: radii.pill,
              }]}
            />
          ) : null}
          {width > 0 ? (
            <View
              pointerEvents="none"
              style={[styles.thumb, {
                left: x - THUMB / 2,
                backgroundColor: colors.surface,
                borderColor: colors.accent,
                borderRadius: radii.pill,
              }]}
            />
          ) : null}
        </View>
        <Stepper sign="+" a11y={t('slider.increase', { label })} onPress={() => nudge(1)} disabled={value >= max} />
      </View>
    </View>
  );
}

function Stepper({ sign, a11y, onPress, disabled }: { sign: string; a11y: string; onPress: () => void; disabled: boolean }) {
  const { colors, radii, minTouchTarget } = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={a11y}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.stepper, {
        width: minTouchTarget, height: minTouchTarget, borderRadius: radii.md, borderColor: colors.border,
        opacity: disabled ? 0.4 : 1, transform: [{ scale: pressed ? 0.96 : 1 }],
      }]}
    >
      <AppText variant="headline" importantForAccessibility="no" accessibilityElementsHidden>
        {sign}
      </AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap' },
  row: { flexDirection: 'row', alignItems: 'center' },
  track: { flex: 1, justifyContent: 'center' },
  rail: { position: 'absolute', left: 0, right: 0, height: 6 },
  segment: { position: 'absolute', height: 6 },
  thumb: { position: 'absolute', width: THUMB, height: THUMB, borderWidth: 3 },
  stepper: { alignItems: 'center', justifyContent: 'center', borderWidth: 1 },
});

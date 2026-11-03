// Today's calories as a ring (prd/08 §3): the arc is what has been eaten, the number is what is
// left. Going over the target is stated plainly ("120 over"), never in an alarm colour (no
// judgement, prd/07 B9). The arc animates over 320 ms unless Reduce motion is on. At large text
// sizes the number moves under the ring, so it is never squeezed inside it.
import React, { useEffect, useRef } from 'react';
import { Animated, Easing, StyleSheet, View, useWindowDimensions } from 'react-native';
import { useTranslation } from 'react-i18next';
import Svg, { Circle } from 'react-native-svg';

import { formatInt } from '@/format/numbers';
import { useTheme } from '@/theme';

import { AppText } from './AppText';
import { useReducedMotion } from './motion';

const AnimatedCircle = Animated.createAnimatedComponent(Circle);

export interface CalorieRingProps {
  eaten: number;
  target: number;
  size?: number;
}

export function CalorieRing({ eaten, target, size = 168 }: CalorieRingProps) {
  const { t } = useTranslation();
  const { colors, motion, stackedFontScale, spacing } = useTheme();
  const { fontScale } = useWindowDimensions();
  const reduced = useReducedMotion();

  const fraction = target > 0 ? Math.min(Math.max(eaten / target, 0), 1) : 0;
  const left = Math.round(target - eaten);
  const over = left < 0;
  const stroke = Math.max(6, Math.round(size / 28));
  const r = (size - stroke) / 2;
  const circumference = 2 * Math.PI * r;

  const progress = useRef(new Animated.Value(reduced ? fraction : 0)).current;
  useEffect(() => {
    if (reduced) {
      progress.setValue(fraction);
      return;
    }
    const animation = Animated.timing(progress, {
      toValue: fraction, duration: motion.slow, easing: Easing.out(Easing.cubic), useNativeDriver: false,
    });
    animation.start();
    return () => animation.stop();
  }, [fraction, reduced, motion.slow, progress]);
  const dashOffset = progress.interpolate({ inputRange: [0, 1], outputRange: [circumference, 0] });

  const number = formatInt(Math.abs(left));
  const caption = over ? t('ring.over') : t('ring.left');
  const label = over
    ? t('ring.a11yOver', { over: number, target: formatInt(target) })
    : t('ring.a11yLeft', { left: number, target: formatInt(target) });
  const stacked = fontScale > stackedFontScale;

  const readout = (
    <View style={styles.readout} testID="ring-readout">
      <AppText variant={stacked ? 'title' : 'display'} numeric>
        {number}
      </AppText>
      <AppText variant="caption" color="onSurfaceMuted">
        {caption}
      </AppText>
    </View>
  );

  return (
    <View
      accessible
      accessibilityRole="progressbar"
      accessibilityLabel={label}
      accessibilityValue={{ min: 0, max: Math.max(Math.round(target), 0), now: Math.max(Math.round(eaten), 0) }}
      style={[styles.wrap, stacked && { gap: spacing.sm }]}
    >
      <View style={{ width: size, height: size }}>
        <Svg width={size} height={size}>
          <Circle cx={size / 2} cy={size / 2} r={r} stroke={colors.track} strokeWidth={stroke} fill="none" />
          <AnimatedCircle
            cx={size / 2}
            cy={size / 2}
            r={r}
            stroke={colors.accent}
            strokeWidth={stroke}
            strokeLinecap="round"
            fill="none"
            strokeDasharray={`${circumference} ${circumference}`}
            strokeDashoffset={dashOffset}
            transform={`rotate(-90 ${size / 2} ${size / 2})`}
          />
        </Svg>
        {stacked ? null : <View testID="ring-overlay" style={StyleSheet.absoluteFill}>{readout}</View>}
      </View>
      {stacked ? readout : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { alignItems: 'center' },
  readout: { flex: 1, alignItems: 'center', justifyContent: 'center' },
});

// The weight chart (prd/07 §3): each day's weigh-in as a dot and the trend as a line, over the
// shown window. Pure drawing: the numbers come from `summarise` (trend.ts), so the chart shows
// exactly what the engine uses.
import React, { useState } from 'react';
import { type LayoutChangeEvent, View } from 'react-native';
import Svg, { Circle, Path } from 'react-native-svg';

import { useTheme } from '@/theme';

import type { TrendPoint } from '../trend';

const HEIGHT = 160;
const PAD = 10;
const DAY_MS = 86_400_000;

const dayNumber = (day: string) => {
  const [y, m, d] = day.split('-').map(Number);
  return Date.UTC(y!, m! - 1, d!) / DAY_MS;
};

/** Points in chart space; exported for tests. */
export function project(dots: readonly TrendPoint[], trend: readonly TrendPoint[], width: number, height = HEIGHT) {
  const all = [...dots, ...trend];
  if (all.length === 0 || width <= 0) return { dots: [], line: '' };
  const days = all.map(([d]) => dayNumber(d));
  const kgs = all.map(([, kg]) => kg);
  const [d0, d1] = [Math.min(...days), Math.max(...days)];
  let [k0, k1] = [Math.min(...kgs), Math.max(...kgs)];
  if (k1 - k0 < 1) [k0, k1] = [k0 - 0.5, k1 + 0.5]; // a flat line still gets some room
  const x = (day: string) => PAD + (d1 === d0 ? (width - 2 * PAD) / 2 : ((dayNumber(day) - d0) / (d1 - d0)) * (width - 2 * PAD));
  const y = (kg: number) => PAD + (1 - (kg - k0) / (k1 - k0)) * (height - 2 * PAD);
  return {
    dots: dots.map(([day, kg]) => ({ cx: x(day), cy: y(kg) })),
    line: trend.map(([day, kg], i) => `${i ? 'L' : 'M'}${x(day).toFixed(1)},${y(kg).toFixed(1)}`).join(' '),
  };
}

export function WeightChart({ dots, trend, label }: { dots: readonly TrendPoint[]; trend: readonly TrendPoint[]; label: string }) {
  const { colors } = useTheme();
  const [width, setWidth] = useState(0);
  const shape = project(dots, trend, width);
  return (
    <View
      style={{ height: HEIGHT }}
      onLayout={(e: LayoutChangeEvent) => setWidth(e.nativeEvent.layout.width)}
      accessible
      accessibilityRole="image"
      accessibilityLabel={label}
    >
      {width > 0 ? (
        <Svg width={width} height={HEIGHT}>
          {shape.line ? <Path d={shape.line} stroke={colors.accent} strokeWidth={3} fill="none" strokeLinecap="round" strokeLinejoin="round" /> : null}
          {shape.dots.map((p, i) => <Circle key={i} cx={p.cx} cy={p.cy} r={3.5} fill={colors.onSurfaceMuted} />)}
        </Svg>
      ) : null}
    </View>
  );
}

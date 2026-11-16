// Line icons drawn with react-native-svg (already a native dependency, so no new build). Shapes
// follow Lucide (ISC licence): a 24-unit box, round caps and joins, 2-unit stroke. Icons are
// decoration: the control that holds one carries the accessible label.
import React from 'react';
import Svg, { Circle, Path, Rect } from 'react-native-svg';

import { type SemanticColors, useTheme } from '@/theme';

const paths = {
  today: ['M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8',
          'M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z'],
  train: ['M6 7v10', 'M3 9.5v5', 'M18 7v10', 'M21 9.5v5', 'M6 12h12'],
  plus: ['M5 12h14', 'M12 5v14'],
  coach: ['M7.9 20A9 9 0 1 0 4 16.1L2 22Z'],
  progress: ['M22 7 13.5 15.5 8.5 10.5 2 17', 'M16 7h6v6'],
  history: ['M12 7v5l3 2'],
  settings: ['M20 7h-9', 'M14 17H5', 'M17 17h3', 'M7 7H4'],
  camera: ['M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z'],
  image: ['m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21'],
  barcode: ['M3 7V5a2 2 0 0 1 2-2h2', 'M17 3h2a2 2 0 0 1 2 2v2', 'M21 17v2a2 2 0 0 1-2 2h-2', 'M7 21H5a2 2 0 0 1-2-2v-2',
            'M8 7v10', 'M12 7v10', 'M16 7v10'],
  search: ['m21 21-4.3-4.3'],
  chevron: ['m9 18 6-6-6-6'],
  check: ['M20 6 9 17l-5-5'],
  more: [],
  close: ['M18 6 6 18', 'm6 6 12 12'],
} as const;

export type IconName = keyof typeof paths;

export interface IconProps {
  name: IconName;
  size?: number;
  color?: keyof SemanticColors;
  strokeWidth?: number;
}

export function Icon({ name, size = 24, color = 'onSurface', strokeWidth = 2 }: IconProps) {
  const { colors } = useTheme();
  const stroke = colors[color];
  const common = { stroke, strokeWidth, fill: 'none', strokeLinecap: 'round', strokeLinejoin: 'round' } as const;
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
         testID={`icon-${name}`}>
      {name === 'history' ? <Circle cx={12} cy={12} r={9} {...common} /> : null}
      {name === 'settings' ? (
        <>
          <Circle cx={9} cy={7} r={2.5} {...common} />
          <Circle cx={15.5} cy={17} r={2.5} {...common} />
        </>
      ) : null}
      {name === 'camera' ? <Circle cx={12} cy={13} r={3} {...common} /> : null}
      {name === 'image' ? (
        <>
          <Rect x={3} y={3} width={18} height={18} rx={2} {...common} />
          <Circle cx={9} cy={9} r={2} {...common} />
        </>
      ) : null}
      {name === 'search' ? <Circle cx={11} cy={11} r={7} {...common} /> : null}
      {name === 'more' ? [5, 12, 19].map((cx) => <Circle key={cx} cx={cx} cy={12} r={1.6} fill={stroke} stroke="none" />) : null}
      {paths[name].map((d) => <Path key={d} d={d} {...common} />)}
    </Svg>
  );
}

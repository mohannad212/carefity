// The theme the app reads through `useTheme()`: the semantic colours for the current light or
// dark scheme, plus the scheme-independent scales. Follows the system setting.
import React, { createContext, useContext, useMemo } from 'react';
import { useColorScheme } from 'react-native';

import { colors, elevation, minTouchTarget, motion, radii, spacing, type, type ColorScheme, type SemanticColors } from './tokens';

export interface Theme {
  scheme: ColorScheme;
  colors: SemanticColors;
  spacing: typeof spacing;
  radii: typeof radii;
  motion: typeof motion;
  elevation: typeof elevation;
  type: typeof type;
  minTouchTarget: number;
}

export function makeTheme(scheme: ColorScheme): Theme {
  return { scheme, colors: colors[scheme], spacing, radii, motion, elevation, type, minTouchTarget };
}

const ThemeContext = createContext<Theme>(makeTheme('dark'));

export function ThemeProvider({ children, scheme }: { children: React.ReactNode; scheme?: ColorScheme }) {
  const system = useColorScheme();
  const active: ColorScheme = scheme ?? (system === 'light' ? 'light' : 'dark');
  const theme = useMemo(() => makeTheme(active), [active]);
  return <ThemeContext.Provider value={theme}>{children}</ThemeContext.Provider>;
}

export function useTheme(): Theme {
  return useContext(ThemeContext);
}

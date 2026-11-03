// Design tokens (prd/08 §9). This folder is the only place a colour value may appear (a lint
// rule enforces it); everything else uses the semantic names below, so dark mode is a token
// swap, never a screen change. The palette is GP2's (U9) until the S4 redesign replaces it.

const palette = {
  ink: '#0E0F12',
  inkRaised: '#17191F',
  inkHigh: '#1F222A',
  paper: '#F7F8FA',
  paperRaised: '#FFFFFF',
  paperHigh: '#EEF0F3',
  textOnInk: '#F5F7FA',
  textOnInkMuted: '#A2A8B3',
  textOnPaper: '#14161B',
  textOnPaperMuted: '#5B6270',
  green: '#3DDC97',
  greenDeep: '#13A36B',
  blue: '#4C9AFF',
  amber: '#FFB74D',
  pink: '#FF7597',
  red: '#E5484D',
  orange: '#F5A623',
  white: '#FFFFFF',
  black: '#000000',
} as const;

export type ColorScheme = 'light' | 'dark';

export interface SemanticColors {
  background: string;
  surface: string;
  surfaceRaised: string;
  onSurface: string;
  onSurfaceMuted: string;
  border: string;
  accent: string;
  onAccent: string;
  success: string;
  warning: string;
  danger: string;
  // The macro colours keep their GP2 meaning everywhere: protein blue, carbs amber, fat pink.
  protein: string;
  carbs: string;
  fat: string;
}

export const colors: Record<ColorScheme, SemanticColors> = {
  dark: {
    background: palette.ink,
    surface: palette.inkRaised,
    surfaceRaised: palette.inkHigh,
    onSurface: palette.textOnInk,
    onSurfaceMuted: palette.textOnInkMuted,
    border: 'rgba(255,255,255,0.08)',
    accent: palette.green,
    onAccent: palette.ink,
    success: palette.green,
    warning: palette.orange,
    danger: palette.red,
    protein: palette.blue,
    carbs: palette.amber,
    fat: palette.pink,
  },
  light: {
    background: palette.paper,
    surface: palette.paperRaised,
    surfaceRaised: palette.paperHigh,
    onSurface: palette.textOnPaper,
    onSurfaceMuted: palette.textOnPaperMuted,
    border: 'rgba(0,0,0,0.08)',
    accent: palette.greenDeep,
    onAccent: palette.white,
    success: palette.greenDeep,
    warning: palette.orange,
    danger: palette.red,
    protein: palette.blue,
    carbs: palette.amber,
    fat: palette.pink,
  },
};

export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;
export const radii = { sm: 8, md: 12, lg: 20, pill: 999 } as const;
export const motion = { fast: 120, base: 200, slow: 320 } as const; // ms

export const elevation = {
  none: { shadowOpacity: 0, elevation: 0 },
  low: { shadowColor: palette.black, shadowOpacity: 0.08, shadowRadius: 4, shadowOffset: { width: 0, height: 1 }, elevation: 1 },
  high: { shadowColor: palette.black, shadowOpacity: 0.16, shadowRadius: 12, shadowOffset: { width: 0, height: 4 }, elevation: 4 },
} as const;

export const type = {
  display: { fontSize: 34, lineHeight: 41, fontWeight: '700' },
  title: { fontSize: 28, lineHeight: 34, fontWeight: '700' },
  headline: { fontSize: 20, lineHeight: 25, fontWeight: '600' },
  body: { fontSize: 16, lineHeight: 22, fontWeight: '400' },
  label: { fontSize: 14, lineHeight: 19, fontWeight: '600' },
  caption: { fontSize: 12, lineHeight: 16, fontWeight: '400' },
} as const;

// Every touchable element is at least 44 × 44 pt (WCAG 2.2 AA, prd/08 §8).
export const minTouchTarget = 44;

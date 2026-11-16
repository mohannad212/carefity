// Design tokens (prd/08 §9), Direction A "Ledger" (ops/milestones/M4-S4-direction.md). This
// folder is the only place a colour value may appear (a lint rule enforces it); everything else
// uses the semantic names below, so dark mode is a token swap, never a screen change. Every
// text pair is WCAG AA in both schemes, which tests/theme.test.ts measures.

const palette = {
  // Cool graphite neutrals, light end.
  paper: '#F2F4F3',
  paperRaised: '#FFFFFF',
  paperSunk: '#E7EBE9',
  inkText: '#111614',
  inkTextMuted: '#59625E',
  // Dark end.
  graphite: '#0C0F0E',
  graphiteRaised: '#151A18',
  graphiteHigh: '#1D2421',
  chalkText: '#EEF2F0',
  chalkTextMuted: '#9AA39F',
  // The one accent: ink emerald.
  emeraldInk: '#0A7450',
  emeraldBright: '#3DD9A0',
  // Macros (meaning fixed since GP2: protein blue, carbs amber, fat pink), a shade per scheme.
  blueInk: '#2F6FDB',
  blueBright: '#5B9BF7',
  amberInk: '#A86F0A',
  amberBright: '#F2A93B',
  pinkInk: '#C94775',
  pinkBright: '#EC7AA0',
  // Status.
  ochreInk: '#8A5A00',
  ochreBright: '#F2C14E',
  redInk: '#B42318',
  redBright: '#F47C72',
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
  /** The unfilled part of rings, bars and slider tracks. */
  track: string;
  /** Behind a sheet or dialog. */
  scrim: string;
  accent: string;
  /** A faint wash of the accent behind something done (a completed set row). Never behind text alone. */
  accentSoft: string;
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
    background: palette.graphite,
    surface: palette.graphiteRaised,
    surfaceRaised: palette.graphiteHigh,
    onSurface: palette.chalkText,
    onSurfaceMuted: palette.chalkTextMuted,
    border: 'rgba(238,242,240,0.12)',
    track: 'rgba(238,242,240,0.10)',
    scrim: 'rgba(0,0,0,0.6)',
    accent: palette.emeraldBright,
    accentSoft: 'rgba(61,217,160,0.14)',
    onAccent: palette.graphite,
    success: palette.emeraldBright,
    warning: palette.ochreBright,
    danger: palette.redBright,
    protein: palette.blueBright,
    carbs: palette.amberBright,
    fat: palette.pinkBright,
  },
  light: {
    background: palette.paper,
    surface: palette.paperRaised,
    surfaceRaised: palette.paperSunk,
    onSurface: palette.inkText,
    onSurfaceMuted: palette.inkTextMuted,
    border: 'rgba(17,22,20,0.12)',
    track: 'rgba(17,22,20,0.08)',
    scrim: 'rgba(17,22,20,0.4)',
    accent: palette.emeraldInk,
    accentSoft: 'rgba(10,116,80,0.10)',
    onAccent: palette.white,
    success: palette.emeraldInk,
    warning: palette.ochreInk,
    danger: palette.redInk,
    protein: palette.blueInk,
    carbs: palette.amberInk,
    fat: palette.pinkInk,
  },
};

export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;
// Surfaces 12, inputs 8, chips and the slider thumb fully round.
export const radii = { sm: 8, md: 12, lg: 20, pill: 999 } as const;
export const motion = { fast: 120, base: 200, slow: 320 } as const; // ms

export const elevation = {
  none: { shadowOpacity: 0, elevation: 0 },
  low: { shadowColor: palette.black, shadowOpacity: 0.06, shadowRadius: 4, shadowOffset: { width: 0, height: 1 }, elevation: 1 },
  high: { shadowColor: palette.black, shadowOpacity: 0.14, shadowRadius: 16, shadowOffset: { width: 0, height: 6 }, elevation: 6 },
} as const;

// Geist for text, Geist Mono for every number (kcal, grams, sets, kg), so columns line up.
// Custom fonts carry their weight in the family name, which is what Android needs.
export const fonts = {
  regular: 'Geist_400Regular',
  medium: 'Geist_500Medium',
  semibold: 'Geist_600SemiBold',
  mono: 'GeistMono_400Regular',
  monoMedium: 'GeistMono_500Medium',
} as const;

export const type = {
  display: { fontFamily: fonts.semibold, fontSize: 34, lineHeight: 40, letterSpacing: -0.6 },
  title: { fontFamily: fonts.semibold, fontSize: 26, lineHeight: 32, letterSpacing: -0.4 },
  headline: { fontFamily: fonts.medium, fontSize: 19, lineHeight: 25, letterSpacing: -0.2 },
  body: { fontFamily: fonts.regular, fontSize: 16, lineHeight: 23 },
  label: { fontFamily: fonts.medium, fontSize: 14, lineHeight: 19 },
  caption: { fontFamily: fonts.regular, fontSize: 12, lineHeight: 16 },
} as const;

export type TypeVariant = keyof typeof type;

// Every touchable element is at least 44 × 44 pt (WCAG 2.2 AA, prd/08 §8).
export const minTouchTarget = 44;

// Text scales with the system setting up to 200% (prd/08 §8). Layouts switch to a stacked form
// once the scale passes this point, instead of shrinking the text.
export const maxFontScale = 2;
export const stackedFontScale = 1.3;

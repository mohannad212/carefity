// Rendering components the way the app does: inside the theme, in a chosen scheme, with the
// strings loaded. Plus the checks every component shares (touch targets, text scaling).
import '@/i18n';

import React from 'react';
import * as RN from 'react-native';
import { StyleSheet } from 'react-native';
import { render, type RenderResult } from '@testing-library/react-native';

import { ThemeProvider, colors, type ColorScheme } from '@/theme';

export const SCHEMES: ColorScheme[] = ['light', 'dark'];
export { colors };

export function renderIn(scheme: ColorScheme, ui: React.ReactElement): Promise<RenderResult> {
  return render(<ThemeProvider scheme={scheme}>{ui}</ThemeProvider>);
}

/** react-native-svg serialises colours as ARGB integers; this is the integer for a token's hex. */
export function svgColor(hex: string): number {
  return (0xff000000 | parseInt(hex.slice(1), 16)) >>> 0;
}

/** Set the system text size the components see (Jest's default is 2). */
export function setFontScale(fontScale: number): void {
  const window = { width: 390, height: 844, scale: 3, fontScale };
  RN.Dimensions.set({ window, screen: window });
}

type Host = { type: unknown; props: Record<string, unknown>; children: unknown[] };

function hosts(screen: RenderResult): Host[] {
  const out: Host[] = [];
  const walk = (node: unknown) => {
    if (!node || typeof node !== 'object') return;
    const n = node as Host;
    out.push(n);
    (n.children ?? []).forEach(walk);
  };
  const json = screen.toJSON();
  (Array.isArray(json) ? json : [json]).forEach(walk);
  return out;
}

function flat(style: unknown): Record<string, unknown> {
  return (StyleSheet.flatten(style as never) ?? {}) as Record<string, unknown>;
}

const TOUCH_ROLES = new Set(['button', 'radio', 'checkbox', 'switch', 'link', 'tab']);

/** Every touchable element's size, so a test can assert the 44 pt minimum. */
export function touchTargets(screen: RenderResult): { label: unknown; width: number; height: number }[] {
  return hosts(screen)
    .filter((n) => TOUCH_ROLES.has(n.props.accessibilityRole as string) || n.props.role === 'button')
    .map((n) => {
      const s = flat(n.props.style);
      const fills = s.position === 'absolute' && s.top === 0 && s.bottom === 0 && s.left === 0 && s.right === 0;
      const size = (k: 'Width' | 'Height') => (fills ? 999 : Math.max(Number(s[k.toLowerCase()] ?? 0), Number(s[`min${k}`] ?? 0)));
      return { label: n.props.accessibilityLabel, width: size('Width'), height: size('Height') };
    });
}

/** The font-scale ceiling on every Text, so a test can assert text grows to 200%. */
export function textScaling(screen: RenderResult): { text: unknown; allow: unknown; max: unknown }[] {
  return hosts(screen)
    .filter((n) => n.type === 'Text')
    .map((n) => ({ text: n.children, allow: n.props.allowFontScaling, max: n.props.maxFontSizeMultiplier }));
}

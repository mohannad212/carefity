// prd/08 §9: dark mode from day one. Both schemes define every semantic token, and the macro
// colours keep their meaning in both.
import { colors } from '@/theme/tokens';

describe('theme tokens', () => {
  it('defines the same semantic tokens in light and dark', () => {
    expect(Object.keys(colors.light).sort()).toEqual(Object.keys(colors.dark).sort());
  });

  it('keeps protein, carbs and fat distinct in both schemes', () => {
    for (const scheme of ['light', 'dark'] as const) {
      const { protein, carbs, fat } = colors[scheme];
      expect(new Set([protein, carbs, fat]).size).toBe(3);
    }
  });
});

// WCAG 2.2 AA (prd/08 §8), measured rather than eyeballed: text 4.5:1 on every surface it sits
// on, the accent's label 4.5:1 on the accent, and the macro colours 3:1 as graphics (§1.4.11).
function luminance(hex: string): number {
  const channel = (i: number) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}
function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

describe.each(['light', 'dark'] as const)('contrast in %s', (scheme) => {
  const c = colors[scheme];
  const grounds = { background: c.background, surface: c.surface, surfaceRaised: c.surfaceRaised };

  it.each(['onSurface', 'onSurfaceMuted', 'accent', 'warning', 'danger'] as const)('%s text is AA on every surface', (token) => {
    for (const ground of Object.values(grounds)) expect(contrast(c[token], ground)).toBeGreaterThanOrEqual(4.5);
  });

  it('the label on the accent is AA', () => {
    expect(contrast(c.onAccent, c.accent)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(['protein', 'carbs', 'fat'] as const)('%s is 3:1 as a graphic on every surface', (token) => {
    for (const ground of Object.values(grounds)) expect(contrast(c[token], ground)).toBeGreaterThanOrEqual(3);
  });
});

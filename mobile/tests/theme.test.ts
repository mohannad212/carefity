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

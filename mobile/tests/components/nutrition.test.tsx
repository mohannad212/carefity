// CalorieRing and MacroBar (prd/08 §3, §9): the numbers are printed and read out, colour is
// never the only signal, both schemes use their own tokens, and 200% text still lays out.
import React from 'react';
import * as RN from 'react-native';
import { act } from '@testing-library/react-native';

import { CalorieRing, MacroBar } from '@/components';

import { SCHEMES, colors, renderIn, setFontScale, svgColor, textScaling } from './helpers';

beforeEach(() => setFontScale(1));
afterEach(() => jest.restoreAllMocks());

describe('CalorieRing', () => {
  it.each(SCHEMES)('shows what is left and reads it out (%s)', async (scheme) => {
    const screen = await renderIn(scheme, <CalorieRing eaten={1240} target={2150} />);
    await act(async () => undefined);
    expect(screen.getByText('910')).toBeTruthy();
    expect(screen.getByText('kcal left')).toBeTruthy();
    const ring = screen.getByRole('progressbar');
    expect(ring.props.accessibilityLabel).toBe('910 kilocalories left of 2,150');
    expect(ring.props.accessibilityValue).toEqual({ min: 0, max: 2150, now: 1240 });
    expect(JSON.stringify(screen.toJSON())).toContain(String(svgColor(colors[scheme].accent)));
  });

  it('states going over plainly, in the same accent, never an alarm colour', async () => {
    const screen = await renderIn('light', <CalorieRing eaten={2270} target={2150} />);
    await act(async () => undefined);
    expect(screen.getByText('120')).toBeTruthy();
    expect(screen.getByText('kcal over')).toBeTruthy();
    expect(screen.getByRole('progressbar').props.accessibilityLabel).toBe('120 kilocalories over the target of 2,150');
    const tree = JSON.stringify(screen.toJSON());
    expect(tree).toContain(String(svgColor(colors.light.accent)));
    expect(tree).not.toContain(String(svgColor(colors.light.danger)));
    expect(tree).not.toContain(colors.light.danger);
  });

  it('moves the number under the ring at large text sizes instead of squeezing it', async () => {
    const normal = await renderIn('light', <CalorieRing eaten={500} target={2000} />);
    await act(async () => undefined);
    expect(normal.queryByTestId('ring-overlay')).toBeTruthy();

    setFontScale(2);
    const large = await renderIn('light', <CalorieRing eaten={500} target={2000} />);
    await act(async () => undefined);
    expect(large.queryByTestId('ring-overlay')).toBeNull();
    expect(large.getByTestId('ring-readout')).toBeTruthy();
    expect(textScaling(large).every((t) => t.allow === true && t.max === 2)).toBe(true);
  });
});

describe('MacroBar', () => {
  it.each(SCHEMES)('prints name and grams, fills in the macro colour (%s)', async (scheme) => {
    const screen = await renderIn(scheme, <MacroBar macro="protein" grams={82} target={140} />);
    expect(screen.getByText('Protein')).toBeTruthy();
    expect(screen.getByText('82 / 140 g')).toBeTruthy();
    const bar = screen.getByRole('progressbar');
    expect(bar.props.accessibilityLabel).toBe('Protein, 82 of 140 grams');
    const fill = RN.StyleSheet.flatten(screen.getByTestId('macro-fill-protein').props.style);
    expect(fill.backgroundColor).toBe(colors[scheme].protein);
    expect(parseFloat(String(fill.width))).toBeCloseTo((82 / 140) * 100, 1);
  });

  it('keeps carbs and fat in their own colours', async () => {
    for (const macro of ['carbs', 'fat'] as const) {
      const screen = await renderIn('dark', <MacroBar macro={macro} grams={10} target={100} />);
      expect(RN.StyleSheet.flatten(screen.getByTestId(`macro-fill-${macro}`).props.style).backgroundColor).toBe(colors.dark[macro]);
    }
  });

  it('caps the bar at full when over, and the grams still say how much', async () => {
    const screen = await renderIn('light', <MacroBar macro="fat" grams={91} target={70} />);
    expect(screen.getByText('91 / 70 g')).toBeTruthy();
    expect(RN.StyleSheet.flatten(screen.getByTestId('macro-fill-fat').props.style).width).toBe('100%');
  });

  it('shows only grams without a target', async () => {
    const screen = await renderIn('light', <MacroBar macro="carbs" grams={131} target={null} />);
    expect(screen.getByText('131 g')).toBeTruthy();
    expect(screen.queryByTestId('macro-fill-carbs')).toBeNull();
    expect(screen.getByLabelText('Carbs, 131 grams')).toBeTruthy();
  });
});

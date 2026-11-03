// prd/08 §8: units.ts is the only place units convert; values round-trip and round for display.
import {
  cmToFtIn, displayFood, displayWeight, foodInputToG, ftInToCm, gToOz, kgToLb, lbToKg, ozToG,
  weightInputToKg,
} from '@/format/units';

describe('units', () => {
  it('round-trips every conversion', () => {
    for (const kg of [0.5, 60, 72.4, 140]) expect(lbToKg(kgToLb(kg))).toBeCloseTo(kg, 10);
    for (const g of [1, 28.35, 180, 1000]) expect(ozToG(gToOz(g))).toBeCloseTo(g, 10);
  });

  it('converts heights to feet and inches and back', () => {
    expect(cmToFtIn(180)).toEqual({ ft: 5, in: 11 });
    expect(ftInToCm(5, 11)).toBeCloseTo(180.34, 2);
  });

  it('rounds for display: weight to 0.1, food to whole grams or 0.1 oz', () => {
    expect(displayWeight(72.46, 'metric')).toBe(72.5);
    expect(displayWeight(72.46, 'imperial')).toBe(159.7);
    expect(displayFood(180.4, 'metric')).toBe(180);
    expect(displayFood(180.4, 'imperial')).toBe(6.4);
  });

  it('stores what the user typed as metric', () => {
    expect(weightInputToKg(160, 'imperial')).toBeCloseTo(72.57, 2);
    expect(weightInputToKg(72.5, 'metric')).toBe(72.5);
    expect(foodInputToG(2, 'imperial')).toBeCloseTo(56.7, 1);
  });
});

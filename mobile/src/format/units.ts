// The only place units are converted (prd/08 §8). The app stores and sends metric; imperial is
// a display and input choice. Rounding for display: weight to 0.1, food to 1 g or 0.1 oz.

export type UnitSystem = 'metric' | 'imperial';

export const KG_PER_LB = 0.45359237;
export const CM_PER_IN = 2.54;
export const G_PER_OZ = 28.349523125;
export const ML_PER_FL_OZ = 29.5735295625;

const round = (value: number, step: number): number => Math.round(value / step) * step;

export const kgToLb = (kg: number): number => kg / KG_PER_LB;
export const lbToKg = (lb: number): number => lb * KG_PER_LB;
export const gToOz = (g: number): number => g / G_PER_OZ;
export const ozToG = (oz: number): number => oz * G_PER_OZ;
export const mlToFlOz = (ml: number): number => ml / ML_PER_FL_OZ;
export const flOzToMl = (flOz: number): number => flOz * ML_PER_FL_OZ;

export function cmToFtIn(cm: number): { ft: number; in: number } {
  const totalIn = Math.round(cm / CM_PER_IN);
  return { ft: Math.floor(totalIn / 12), in: totalIn % 12 };
}

export function ftInToCm(ft: number, inches: number): number {
  return (ft * 12 + inches) * CM_PER_IN;
}

/** A body weight for display, rounded to 0.1 in the user's unit. */
export function displayWeight(kg: number, system: UnitSystem): number {
  return Number(round(system === 'metric' ? kg : kgToLb(kg), 0.1).toFixed(1));
}

/** A food amount for display: whole grams, or ounces to 0.1. */
export function displayFood(g: number, system: UnitSystem): number {
  return system === 'metric' ? Math.round(g) : Number(round(gToOz(g), 0.1).toFixed(1));
}

/** What the user typed in their unit, as the metric value the API stores. */
export function weightInputToKg(value: number, system: UnitSystem): number {
  return system === 'metric' ? value : lbToKg(value);
}

export function foodInputToG(value: number, system: UnitSystem): number {
  return system === 'metric' ? value : ozToG(value);
}

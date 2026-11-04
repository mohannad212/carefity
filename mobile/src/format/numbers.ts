// Numbers for display, in the device's locale (prd/08 §8): "2,150" in English, "2.150" in
// German. Whole numbers only; units are added by the caller's translated string.
import { deviceLocale } from '@/i18n';

let formatter: Intl.NumberFormat | null = null;

export function formatInt(value: number): string {
  formatter ??= new Intl.NumberFormat(deviceLocale(), { maximumFractionDigits: 0 });
  return formatter.format(Math.round(value));
}

let decimals: Intl.NumberFormat | null = null;

/** A load or weight with up to two decimals: "62.5" or "62,5", as the locale writes it. */
export function formatDecimal(value: number): string {
  decimals ??= new Intl.NumberFormat(deviceLocale(), { maximumFractionDigits: 2 });
  return decimals.format(value);
}

/** A number the user typed, with either decimal mark ("72,5" or "72.5"); null if it isn't one. */
export function parseDecimal(text: string): number | null {
  const cleaned = text.trim().replace(',', '.');
  if (!/^\d+(\.\d+)?$/.test(cleaned)) return null;
  return Number(cleaned);
}

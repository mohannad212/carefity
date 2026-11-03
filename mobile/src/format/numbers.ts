// Numbers for display, in the device's locale (prd/08 §8): "2,150" in English, "2.150" in
// German. Whole numbers only; units are added by the caller's translated string.
import { deviceLocale } from '@/i18n';

let formatter: Intl.NumberFormat | null = null;

export function formatInt(value: number): string {
  formatter ??= new Intl.NumberFormat(deviceLocale(), { maximumFractionDigits: 0 });
  return formatter.format(Math.round(value));
}

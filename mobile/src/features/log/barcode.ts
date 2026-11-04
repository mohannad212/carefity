// Barcode lookup (prd/02 §5.6, E2E-9): the server normalises the code to GTIN-14 and answers
// from our own Open Food Facts import first. The outcomes the screen shows are named here.
import { ApiError, NetworkError } from '@/api/errors';
import { type Food, fetchers } from '@/api/endpoints';

export type BarcodeOutcome =
  | { kind: 'found'; food: Food }
  | { kind: 'notFound' }
  | { kind: 'invalid' }
  | { kind: 'offline' }
  | { kind: 'error'; error: unknown };

/** The digits of a typed or scanned code; retail barcodes have 8, 12, 13 or 14. */
export function cleanBarcode(raw: string): string | null {
  const digits = raw.replace(/[\s-]/g, '');
  return /^(\d{8}|\d{12,14})$/.test(digits) ? digits : null;
}

export async function lookupBarcode(raw: string, fetch = fetchers.barcode): Promise<BarcodeOutcome> {
  const gtin = cleanBarcode(raw);
  if (!gtin) return { kind: 'invalid' };
  try {
    return { kind: 'found', food: await fetch(gtin) };
  } catch (error) {
    if (error instanceof NetworkError) return { kind: 'offline' };
    if (error instanceof ApiError && error.code === 'FOOD_NOT_FOUND') return { kind: 'notFound' };
    if (error instanceof ApiError && error.status === 422) return { kind: 'invalid' };
    return { kind: 'error', error };
  }
}

// InBody on the phone (prd/07 §2, prd/02 §5.11, B1): a photo of the result sheet, or a PDF
// export (LookinBody, a clinic's email), goes to
// `POST /v1/inbody`, the extraction job is polled, the user reviews every flagged field
// (correcting values through `PATCH`), and confirms; only a confirmed reading changes targets.
import { requireOptionalNativeModule } from 'expo';
import { File } from 'expo-file-system';

import { type ApiClient, api } from '@/api/client';
import type { Schemas } from '@/api/endpoints';
import { localInstant, timeZone } from '@/format/dates';

export type Reading = Schemas['InBodyReading'];
export type Job = Schemas['JobOut'];

export const inbodyKeys = {
  all: ['inbody'] as const,
  list: ['inbody', 'list'] as const,
  one: (id: string) => ['inbody', id] as const,
};

/** The usage feature behind the free allowance (1 a month, `00 §5`). */
export const FEATURE = 'inbody_extract';

/** The values in reading order, with their unit (`app/body/inbody/schema.py`). */
export const FIELDS = [
  ['weight_kg', 'kg'],
  ['skeletal_muscle_mass_kg', 'kg'],
  ['body_fat_mass_kg', 'kg'],
  ['percent_body_fat', '%'],
  ['lean_body_mass_kg', 'kg'],
  ['total_body_water_l', 'L'],
  ['ecw_tbw_ratio', ''],
  ['visceral_fat_level', ''],
  ['bmr_kcal', 'kcal'],
  ['inbody_score', ''],
] as const;
export type Field = (typeof FIELDS)[number][0];

/** The database's ranges (`schema.py` DB_RANGES): a correction outside one can't be stored. */
export const RANGES: Record<Field, readonly [number, number]> = {
  weight_kg: [25, 350],
  skeletal_muscle_mass_kg: [5, 120],
  body_fat_mass_kg: [0.5, 250],
  lean_body_mass_kg: [10, 200],
  percent_body_fat: [2, 75],
  total_body_water_l: [10, 150],
  ecw_tbw_ratio: [0.3, 0.45],
  visceral_fat_level: [1, 30],
  bmr_kcal: [500, 4000],
  inbody_score: [0, 100],
};

/** The server's limit (`inbody_max_upload_mb`); a bigger PDF is refused before it's sent. */
export const MAX_PDF_BYTES = 10 * 1024 * 1024;

export class PdfTooLarge extends Error {}

/**
 * Whether this binary has the document picker's native code. A development build made before
 * `expo-document-picker` was added doesn't, and importing the package there throws, so it's
 * only loaded once this says yes; until then the PDF option is hidden.
 */
export function pdfSupported(): boolean {
  return requireOptionalNativeModule('ExpoDocumentPicker') != null;
}

/**
 * A PDF export from the system document picker (Files, iCloud, Drive), copied into the cache so
 * it can be read. The server checks it's a real PDF of 1-5 pages. Null when cancelled.
 */
export async function pickPdf(): Promise<{ uri: string } | null> {
  const DocumentPicker = await import('expo-document-picker');
  const result = await DocumentPicker.getDocumentAsync({ type: 'application/pdf', copyToCacheDirectory: true, multiple: false });
  const asset = result.canceled ? undefined : result.assets[0];
  if (!asset) return null;
  if (asset.size != null && asset.size > MAX_PDF_BYTES) throw new PdfTooLarge();
  return { uri: asset.uri };
}

export async function uploadSheet(uri: string, client: ApiClient = api, now: Date = new Date()): Promise<Schemas['InBodyStarted']> {
  const form = new FormData();
  form.append('file', new File(uri) as unknown as Blob);
  form.append('measured_at', localInstant(now));
  form.append('timezone', timeZone());
  return client.request('POST', '/v1/inbody', { body: form, timeoutMs: 30_000 });
}

const FINISHED = new Set(['succeeded', 'failed', 'dead']);

/** Polls `GET /v1/jobs/{id}` at the server's `poll_after_ms` until the job ends. */
export async function waitForJob(
  jobId: string, client: ApiClient = api,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
  maxPolls = 120,
): Promise<Job> {
  for (let i = 0; i < maxPolls; i++) {
    const job = await client.get<Job>(`/v1/jobs/${jobId}`);
    if (FINISHED.has(job.status)) return job;
    await sleep(Math.min(Math.max(job.poll_after_ms ?? 1500, 500), 5000));
  }
  throw new Error('the reading is taking too long');
}

export const getReading = (id: string, client: ApiClient = api) => client.get<Reading>(`/v1/inbody/${id}`);

export async function listConfirmed(client: ApiClient = api): Promise<Reading[]> {
  const page = await client.get<Schemas['InBodyPage']>('/v1/inbody?limit=50');
  return page.items.filter((r) => r.confirmed);
}

export function correct(reading: Reading, values: Partial<Record<Field, number>>, client: ApiClient = api): Promise<Reading> {
  return client.request<Reading>('PATCH', `/v1/inbody/${reading.id}`, { body: { row_version: reading.row_version, values } });
}

export function confirm(reading: Reading, reviewed: string[], keepSource: boolean, client: ApiClient = api): Promise<Schemas['InBodyConfirmed']> {
  return client.request('POST', `/v1/inbody/${reading.id}/confirm`, {
    body: { row_version: reading.row_version, reviewed_fields: reviewed, keep_source: keepSource },
  });
}

/** True once every flagged field has been looked at: nothing unreviewed can be confirmed. */
export function canConfirm(reading: Reading, reviewed: ReadonlySet<string>): boolean {
  return reading.fields_needing_review.every((f) => reviewed.has(f));
}

/** `{used, limit}` for the InBody allowance, or null when it's unlimited (Pro). */
export function allowance(usage: readonly Schemas['UsageOut'][] | undefined): { used: number; limit: number; resetsAt: string } | null {
  const u = usage?.find((x) => x.feature === FEATURE);
  if (!u || u.limit == null) return null;
  return { used: u.used, limit: u.limit + (u.bonus ?? 0), resetsAt: u.resets_at };
}

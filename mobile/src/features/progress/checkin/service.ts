// Check-in photos (prd/07 §4.1–§4.2, B5 amended 2026-11-13; prd/02 §5.12). The user adds each
// view with the system camera or from the library; the server is the only checker. A photo that
// fails any check is not stored, and the rejection lists every failed check so the screen can
// show all the fixes before a retake.
import { File } from 'expo-file-system';
import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';
import * as ImagePicker from 'expo-image-picker';

import { type ApiClient, api } from '@/api/client';
import type { Schemas } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { newId } from '@/api/ids';
import { localInstant, timeZone } from '@/format/dates';

export type Checkin = Schemas['Checkin'];
export type View = 'front' | 'side' | 'back';
export type Source = 'camera' | 'library';
export type Picked = { uri: string; source: Source };

export const VIEWS: readonly View[] = ['front', 'side', 'back'];

/** `PHOTO_REJECTED`: nothing was stored; `checks` lists every fix, in prd/07 §4.2's order. */
export type Rejection = { reason: string; checks: string[] };

export function createCheckin(client: ApiClient = api, now: Date = new Date()): Promise<Checkin> {
  return client.request<Checkin>('POST', '/v1/checkins', {
    body: { id: newId(now.getTime()), taken_at: localInstant(now), timezone: timeZone() },
    maxAttempts: 2,
  });
}

/** `capture_meta` for a photo the app didn't take itself: no tilt, so no tilt advice (§4.2). */
export function captureMeta(source: Source): string {
  return JSON.stringify({ source });
}

export type UploadResult = { ok: true; checkin: Checkin } | { ok: false; rejection: Rejection };

export async function uploadPhoto(
  checkinId: string, view: View, picked: Picked, client: ApiClient = api,
): Promise<UploadResult> {
  const form = new FormData();
  // expo/fetch sends an expo-file-system File's bytes as a multipart part (as recognitions.ts).
  form.append('image', new File(picked.uri) as unknown as Blob);
  form.append('capture_meta', captureMeta(picked.source));
  try {
    const checkin = await client.request<Checkin>('PUT', `/v1/checkins/${checkinId}/photos/${view}`, {
      body: form, timeoutMs: 30_000,
    });
    if (!checkin.photos[view]) throw new Error(`the server returned no ${view} photo`);
    return { ok: true, checkin };
  } catch (error) {
    if (error instanceof ApiError && error.code === 'PHOTO_REJECTED') {
      const d = error.details as { reason?: string; check?: string; checks?: string[] };
      const checks = d.checks?.length ? d.checks : [d.check ?? 'one_person'];
      return { ok: false, rejection: { reason: d.reason ?? 'no_person', checks } };
    }
    throw error;
  }
}

/** prd/07 §7 `CHECKIN_REMINDER_DAYS`: a check-in every 4 weeks (the reminder is prd/10's). */
export const CHECKIN_EVERY_DAYS = 28;

export const checkinKeys = { latest: ['checkins', 'latest'] as const };

/** The latest complete check-in, or null. Its photo URLs are signed for 5 minutes (02 §5.12). */
export async function latestCheckin(client: ApiClient = api): Promise<Checkin | null> {
  const page = await client.get<{ items: Checkin[] }>('/v1/checkins?limit=5');
  return page.items.find((c) => c.status === 'complete') ?? null;
}

/** The local date the next check-in is due: the last one's date plus 4 weeks. */
export function nextDue(lastLocalDate: string, days: number = CHECKIN_EVERY_DAYS): string {
  const [y, m, d] = lastLocalDate.split('-').map(Number) as [number, number, number];
  const due = new Date(Date.UTC(y, m - 1, d + days));
  return due.toISOString().slice(0, 10);
}

/** Deletes a check-in and its photos: rows at once, files through the cleanup (prd/07 §4.8). */
export function deleteCheckin(checkinId: string, client: ApiClient = api): Promise<void> {
  return client.request<void>('DELETE', `/v1/checkins/${checkinId}`, { maxAttempts: 2 });
}

export function completeCheckin(checkinId: string, client: ApiClient = api): Promise<Checkin> {
  return client.request<Checkin>('POST', `/v1/checkins/${checkinId}/complete`, { maxAttempts: 2 });
}

/** The server stores a 2048 px long edge (prd/07 §4.3) and accepts JPEG only. */
export const LONG_EDGE = 2048;
export const QUALITY = 0.9;

/**
 * Re-encode as JPEG: iPhone photos are HEIC by default, which the server refuses
 * (`IMAGE_BAD_FORMAT`). Scaled to the stored size so the upload stays small.
 */
export async function toJpeg(uri: string, width: number, height: number): Promise<string> {
  const context = ImageManipulator.manipulate(uri);
  if (Math.max(width, height) > LONG_EDGE) context.resize(width >= height ? { width: LONG_EDGE } : { height: LONG_EDGE });
  const image = await context.renderAsync();
  const saved = await image.saveAsync({ compress: QUALITY, format: SaveFormat.JPEG });
  return saved.uri;
}

/**
 * The system camera or the library (no photo-library permission needed for the picker),
 * re-encoded as JPEG; the server then strips EXIF and re-encodes again (B8). Null when cancelled.
 */
export async function pickPhoto(source: Source): Promise<Picked | null> {
  const options: ImagePicker.ImagePickerOptions = { mediaTypes: ['images'], quality: 1, exif: false };
  if (source === 'camera') {
    const permission = await ImagePicker.requestCameraPermissionsAsync();
    if (!permission.granted) throw new CameraRefused();
  }
  const result = source === 'camera'
    ? await ImagePicker.launchCameraAsync(options)
    : await ImagePicker.launchImageLibraryAsync(options);
  const asset = result.canceled ? undefined : result.assets[0];
  return asset ? { uri: await toJpeg(asset.uri, asset.width, asset.height), source } : null;
}

export class CameraRefused extends Error {}

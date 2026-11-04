// `POST /v1/recognitions` (prd/02 §5.5): the photo as JPEG plus the `capture` JSON. Depth
// (LiDAR / ARCore) needs the native capture module of a later milestone, so every photo is
// `monocular` for now and the server estimates the portion from the image alone.
import { File } from 'expo-file-system';

import { timeZone } from '@/format/dates';
import type { QueuedPhoto, RecognitionOut } from '@/offline/photos';

import { type ApiClient, api } from './client';

export function captureJson(photo: Pick<QueuedPhoto, 'photo_id' | 'captured_at' | 'width' | 'height'>, tz: string = timeZone()) {
  return {
    photo_id: photo.photo_id,
    captured_at: photo.captured_at,
    timezone: tz,
    depth_source: 'monocular',
    image_size: { width: photo.width, height: photo.height },
  };
}

export async function recognisePhoto(photo: QueuedPhoto, client: ApiClient = api): Promise<RecognitionOut> {
  const form = new FormData();
  // expo/fetch sends an expo-file-system File's bytes as a multipart part (it has `bytes()`).
  form.append('image', new File(photo.file_uri) as unknown as Blob);
  form.append('capture', JSON.stringify(captureJson(photo)));
  return client.request<RecognitionOut>('POST', '/v1/recognitions', { body: form, timeoutMs: 30_000 });
}

export function deletePhotoFile(uri: string): void {
  const file = new File(uri);
  if (file.exists) file.delete();
}

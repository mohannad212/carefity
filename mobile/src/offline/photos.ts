// Meal photos waiting for recognition (prd/08 §4.1, "Offline"). A photo taken without a
// connection is kept on the phone as "waiting for connection"; recognition runs once the phone
// is back online, and the result waits here until the user confirms it. Nothing is logged
// without that confirmation.
//
// - **States:** `waiting` → `recognising` → `ready` (the result is stored) or `failed` (the
//   server refused the photo: a 4xx other than a quota). A network error, 5xx, 429 or
//   `INFERENCE_UNAVAILABLE` puts the photo back to `waiting` for the next trigger.
// - **One run at a time:** the triggers (shutter, foreground, network back, the 15-minute
//   tick) share one run, so a photo is never sent twice at once.
// - **A crash mid-request** leaves `recognising`; `recover()` puts it back to `waiting`.
// - **No idempotency key reuse:** a multipart body's boundary differs on every attempt, so a
//   reused key would be `IDEMPOTENCY_KEY_REUSED`; each attempt is its own request.
import type { components } from '@/types/api.gen';
import { ApiError, isRetryable } from '@/api/errors';

import type { SqlDb } from './db';

export type RecognitionOut = components['schemas']['RecognitionOut'];
export type PhotoState = 'waiting' | 'recognising' | 'ready' | 'failed';

export interface QueuedPhoto {
  photo_id: string;
  file_uri: string;
  /** When the shutter was pressed: local time with the phone's offset. */
  captured_at: string;
  width: number;
  height: number;
  state: PhotoState;
  attempts: number;
  result: RecognitionOut | null;
  /** The error code of the last failed attempt. */
  last_error: string | null;
}

type Row = Omit<QueuedPhoto, 'result'> & { result: string | null };

export interface PhotoQueueDeps {
  db: SqlDb;
  recognise: (photo: QueuedPhoto) => Promise<RecognitionOut>;
  /** Remove the image file; the queue never keeps a photo it no longer needs. */
  deleteFile: (uri: string) => void;
  /** After any change, so the screens re-read. */
  onChange?: () => void;
}

const parse = (row: Row): QueuedPhoto => ({ ...row, result: row.result ? (JSON.parse(row.result) as RecognitionOut) : null });

/** Whether a failed attempt is worth repeating later. */
export function shouldRetry(error: unknown): boolean {
  return isRetryable(error) || (error instanceof ApiError && error.code === 'INFERENCE_UNAVAILABLE');
}

export class PhotoQueue {
  private running: Promise<void> | null = null;
  private again = false;

  constructor(private readonly deps: PhotoQueueDeps) {}

  async add(photo: Pick<QueuedPhoto, 'photo_id' | 'file_uri' | 'captured_at' | 'width' | 'height'>): Promise<void> {
    await this.deps.db.run(
      'INSERT INTO photo_queue (photo_id, file_uri, captured_at, width, height) VALUES (?, ?, ?, ?, ?)',
      [photo.photo_id, photo.file_uri, photo.captured_at, photo.width, photo.height],
    );
    this.changed();
  }

  async get(photoId: string): Promise<QueuedPhoto | null> {
    const row = await this.deps.db.first<Row>('SELECT * FROM photo_queue WHERE photo_id = ?', [photoId]);
    return row ? parse(row) : null;
  }

  /** Every photo the user hasn't confirmed or discarded yet, oldest first. */
  async list(): Promise<QueuedPhoto[]> {
    return (await this.deps.db.all<Row>('SELECT * FROM photo_queue ORDER BY captured_at, photo_id')).map(parse);
  }

  /** Recognise every waiting photo. Concurrent calls join the run under way, which goes round once more. */
  process(): Promise<void> {
    if (this.running) {
      this.again = true;
      return this.running;
    }
    this.running = (async () => {
      do {
        this.again = false;
        const waiting = await this.deps.db.all<Row>("SELECT * FROM photo_queue WHERE state = 'waiting' ORDER BY captured_at");
        for (const row of waiting) await this.recogniseOne(parse(row));
      } while (this.again);
    })().finally(() => {
      this.running = null;
    });
    return this.running;
  }

  private async recogniseOne(photo: QueuedPhoto): Promise<void> {
    const claimed = await this.deps.db.run(
      "UPDATE photo_queue SET state = 'recognising', attempts = attempts + 1 WHERE photo_id = ? AND state = 'waiting'",
      [photo.photo_id],
    );
    if (!claimed) return;
    this.changed();
    let result: RecognitionOut;
    try {
      result = await this.deps.recognise(photo);
    } catch (error) {
      const code = error instanceof ApiError ? error.code : 'NETWORK';
      const next: PhotoState = shouldRetry(error) ? 'waiting' : 'failed';
      await this.deps.db.run('UPDATE photo_queue SET state = ?, last_error = ? WHERE photo_id = ?', [next, code, photo.photo_id]);
      this.changed();
      return;
    }
    await this.deps.db.run("UPDATE photo_queue SET state = 'ready', result = ?, last_error = NULL WHERE photo_id = ?",
                           [JSON.stringify(result), photo.photo_id]);
    this.changed();
  }

  /** Try a failed photo again (the user tapped Retry). */
  async retry(photoId: string): Promise<void> {
    await this.deps.db.run("UPDATE photo_queue SET state = 'waiting' WHERE photo_id = ? AND state = 'failed'", [photoId]);
    this.changed();
  }

  /** The meal was saved, or the user threw the photo away: forget it and delete the image. */
  async discard(photoId: string): Promise<void> {
    const photo = await this.get(photoId);
    await this.deps.db.run('DELETE FROM photo_queue WHERE photo_id = ?', [photoId]);
    if (photo) this.safeDelete(photo.file_uri);
    this.changed();
  }

  /** After a crash or a kill mid-request. */
  async recover(): Promise<void> {
    await this.deps.db.run("UPDATE photo_queue SET state = 'waiting' WHERE state = 'recognising'");
  }

  /** Sign-out: no photo of this account stays on the phone (prd/08 §4.6). */
  async clear(): Promise<void> {
    const rows = await this.deps.db.all<{ file_uri: string }>('SELECT file_uri FROM photo_queue');
    await this.deps.db.run('DELETE FROM photo_queue');
    for (const r of rows) this.safeDelete(r.file_uri);
    this.changed();
  }

  private safeDelete(uri: string): void {
    try {
      this.deps.deleteFile(uri);
    } catch {
      // already gone
    }
  }

  private changed(): void {
    this.deps.onChange?.();
  }
}

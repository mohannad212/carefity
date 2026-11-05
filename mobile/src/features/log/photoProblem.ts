// What a photo's last failed attempt means for the user (prd/08 §4.1). The server's code is kept
// in the photo queue (`last_error`); this turns it into the message and the way forward:
// - `no_food` / `unclear`: the same photo will never work, so there's no "Try again", only
//   another photo or a search;
// - `busy`: the server couldn't recognise it right now (it waits and is retried by itself), which
//   is not the same as being offline;
// - `offline`: no connection;
// - `other`: anything else, where trying again may help.
export type PhotoProblem = 'no_food' | 'unclear' | 'busy' | 'offline' | 'other';

const UNCLEAR = new Set(['IMAGE_TOO_BLURRY', 'IMAGE_POOR_LIGHTING', 'IMAGE_TOO_SMALL', 'IMAGE_BAD_FORMAT',
                         'IMAGE_TOO_LARGE']);
const BUSY = new Set(['INFERENCE_UNAVAILABLE', 'SERVICE_UNAVAILABLE', 'RATE_LIMITED', 'INTERNAL_ERROR']);

export function photoProblem(lastError: string | null | undefined): PhotoProblem {
  if (!lastError || lastError === 'NETWORK') return 'offline';
  if (lastError === 'NO_FOOD_DETECTED') return 'no_food';
  if (UNCLEAR.has(lastError)) return 'unclear';
  if (BUSY.has(lastError)) return 'busy';
  return 'other';
}

/** Whether "Try again" can help: never for a photo the server judged unusable. */
export function canRetry(problem: PhotoProblem): boolean {
  return problem !== 'no_food' && problem !== 'unclear';
}

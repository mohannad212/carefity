// The error envelope (prd/02 §3.1) as one error type, and the rules that decide what the app
// does with each failure (prd/02 §3.2, §7.3; prd/08 §6.1). `code` is stable forever, so the
// app switches on it; a code it doesn't know is handled by its HTTP status (prd/02 §9.1).

/** Codes that end the session. Every other 401 refreshes or is shown, never signs out. */
export const SIGN_OUT_CODES: ReadonlySet<string> = new Set([
  'REFRESH_TOKEN_INVALID',
  'REFRESH_TOKEN_REUSED',
  'ACCOUNT_DELETION_PENDING',
]);

/** Codes that mean "refresh the access token and retry once". */
export const REFRESH_CODES: ReadonlySet<string> = new Set(['TOKEN_EXPIRED', 'UNAUTHORIZED']);

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly requestId: string | null;
  /** Seconds from `Retry-After`, when the server sent it. */
  readonly retryAfter: number | null;

  constructor(init: {
    status: number;
    code: string;
    message: string;
    details?: Record<string, unknown>;
    requestId?: string | null;
    retryAfter?: number | null;
  }) {
    super(init.message);
    this.name = 'ApiError';
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? {};
    this.requestId = init.requestId ?? null;
    this.retryAfter = init.retryAfter ?? null;
  }
}

/** The request never got an HTTP response: offline, DNS, TLS, a timeout. */
export class NetworkError extends Error {
  constructor(message: string, readonly cause?: unknown) {
    super(message);
    this.name = 'NetworkError';
  }
}

/** The fallback code for a status, when the body isn't the envelope (a proxy page, an empty 502). */
function codeForStatus(status: number): string {
  if (status === 401) return 'UNAUTHORIZED';
  if (status === 403) return 'FORBIDDEN';
  if (status === 404) return 'NOT_FOUND';
  if (status === 409) return 'VERSION_CONFLICT';
  if (status === 413) return 'PAYLOAD_TOO_LARGE';
  if (status === 422) return 'VALIDATION_ERROR';
  if (status === 426) return 'UPGRADE_REQUIRED';
  if (status === 429) return 'RATE_LIMITED';
  if (status === 503) return 'SERVICE_UNAVAILABLE';
  if (status >= 500) return 'INTERNAL_ERROR';
  return 'MALFORMED_REQUEST';
}

/** `Retry-After` as seconds: a number, or an HTTP date. */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | null {
  if (value == null || value.trim() === '') return null;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, seconds);
  const at = Date.parse(value);
  return Number.isNaN(at) ? null : Math.max(0, Math.ceil((at - now) / 1000));
}

/** Turn a non-2xx response's status, headers and body text into an `ApiError`. */
export function toApiError(status: number, headers: Headers, bodyText: string): ApiError {
  let envelope: unknown = null;
  try {
    envelope = bodyText ? JSON.parse(bodyText) : null;
  } catch {
    envelope = null;
  }
  const error = (envelope as { error?: Record<string, unknown> } | null)?.error;
  const valid = error != null && typeof error.code === 'string';
  return new ApiError({
    status,
    code: valid ? (error.code as string) : codeForStatus(status),
    message: valid && typeof error.message === 'string' ? error.message : `HTTP ${status}`,
    details: valid && typeof error.details === 'object' && error.details ? (error.details as Record<string, unknown>) : {},
    requestId: (valid && typeof error.request_id === 'string' ? error.request_id : null) ?? headers.get('x-request-id'),
    retryAfter: parseRetryAfter(headers.get('retry-after')),
  });
}

/** May this failure be retried automatically (prd/02 §7.3)? Any other 4xx is shown or reported. */
export function isRetryable(error: unknown): boolean {
  if (error instanceof NetworkError) return true;
  if (!(error instanceof ApiError)) return false;
  if (error.status >= 500) return true;
  if (error.status === 429) return error.code !== 'QUOTA_EXHAUSTED' && error.code !== 'TOO_MANY_ATTEMPTS';
  return error.code === 'IDEMPOTENCY_IN_PROGRESS';
}

/** Exponential backoff with full jitter, 1 s up to 60 s; `Retry-After` wins when it's longer. */
export function backoffMs(attempt: number, retryAfter: number | null = null, random: () => number = Math.random): number {
  const ceiling = Math.min(60_000, 1000 * 2 ** Math.max(0, attempt - 1));
  const jittered = Math.max(1000, Math.round(ceiling * random()));
  return retryAfter != null ? Math.max(jittered, retryAfter * 1000) : jittered;
}

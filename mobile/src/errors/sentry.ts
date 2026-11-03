// Crash and error reports through Sentry (prd/08 §11, prd/12, PR-4). Nothing personal goes
// with them:
// - `beforeSend` removes every field named in the sensitive list, wherever it sits (extra,
//   contexts, tags, breadcrumbs, the request), drops request bodies, cookies and query
//   strings, removes credentials from headers, and reduces the user to their id;
// - breadcrumbs never carry request or response bodies;
// - the request ID of a failed API call is attached as a tag, so support can find the
//   server's log line without any content.
// Without `EXPO_PUBLIC_SENTRY_DSN` (development, tests, until the project exists) it does nothing.
import { ApiError } from '@/api/errors';

/** Field names whose values never leave the phone in a report (credentials and health data). */
export const SENSITIVE_FIELDS: ReadonlySet<string> = new Set([
  // credentials
  'password', 'token', 'access_token', 'refresh_token', 'reauth_token', 'id_token', 'authorization', 'cookie',
  'x-reauth-token', 'idempotency-key',
  // identity
  'email', 'birth_date', 'display_name', 'name',
  // body and nutrition
  'weight_kg', 'height_cm', 'body_fat', 'body_fat_pct', 'sex', 'kcal', 'protein_g', 'carbs_g', 'fat_g', 'fiber_g',
  'quantity_g', 'items', 'totals', 'summary', 'targets', 'note', 'meals', 'food', 'foods',
  // coach and safety
  'message', 'messages', 'text', 'content', 'injuries', 'food_exclusions', 'answers', 'screenings',
]);

/** Also any `*_g`, `*_kg`, `*_cm` or `*_pct` field: they are amounts of food or body. */
const AMOUNT = /_(g|kg|cm|pct)$/i;

export const isSensitive = (key: string): boolean => SENSITIVE_FIELDS.has(key.toLowerCase()) || AMOUNT.test(key);

const REMOVED = '[removed]';

function scrubValue(value: unknown, depth = 0): unknown {
  if (depth > 8 || value == null || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map((v) => scrubValue(v, depth + 1));
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
    out[k] = isSensitive(k) ? REMOVED : scrubValue(v, depth + 1);
  }
  return out;
}

type Json = Record<string, unknown>;

/** Sentry's `beforeSend`: the event with every sensitive field removed. */
export function scrubEvent<E extends Json>(event: E): E {
  const e = scrubValue(event) as Json;
  const request = e.request as Json | undefined;
  if (request) {
    delete request.data;
    delete request.cookies;
    delete request.query_string;
  }
  const user = event.user as Json | undefined;
  if (user) e.user = typeof user.id === 'string' ? { id: user.id } : {};
  return e as E;
}

/** Sentry's `beforeBreadcrumb`: no bodies, and nothing sensitive in what's left. */
export function scrubBreadcrumb<B extends Json>(crumb: B): B {
  const data = crumb.data as Json | undefined;
  if (!data) return crumb;
  const { body: _b, request_body: _rq, response_body: _rs, ...rest } = data;
  void _b;
  void _rq;
  void _rs;
  return { ...crumb, data: scrubValue(rest) };
}

/** The part of the Sentry SDK this module uses. */
export interface SentryLike {
  init(options: Json): unknown;
  captureException(error: unknown, hint?: Json): unknown;
}

let sdk: SentryLike | null = null;

export function initSentry(dsn: string | undefined = process.env.EXPO_PUBLIC_SENTRY_DSN, load?: () => SentryLike): boolean {
  if (!dsn) return false;
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  sdk = load ? load() : (require('@sentry/react-native') as SentryLike);
  sdk.init({
    dsn,
    environment: __DEV__ ? 'development' : 'production',
    sendDefaultPii: false,
    attachScreenshot: false,
    attachViewHierarchy: false,
    maxBreadcrumbs: 50,
    beforeSend: (event: Json) => scrubEvent(event),
    beforeBreadcrumb: (crumb: Json) => scrubBreadcrumb(crumb),
  });
  return true;
}

/** Report an unexpected error, with the API request ID when there is one. */
export function reportError(error: unknown): void {
  if (!sdk) return;
  const requestId = error instanceof ApiError ? error.requestId : null;
  sdk.captureException(error, requestId ? { tags: { request_id: requestId } } : undefined);
}

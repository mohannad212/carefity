// The one way the app talks to `/v1` (prd/08 §6.1, prd/02 §2.2, §4.8, §7.3).
//
// - Every request carries `X-App-Version`, `X-Platform`, `X-Device-Id`, `X-Request-Id`, and the
//   access token when there is one. Every mutating request carries an `Idempotency-Key`, made
//   once per logical operation and reused on every retry: the caller passes the key (the outbox
//   passes its `op_id`), or one `request()` call is one operation.
// - `TOKEN_EXPIRED` / `UNAUTHORIZED` refresh the session **one refresh at a time**: every
//   request that fails waits on the same promise, then retries once. Two refreshes with the
//   same refresh token would trip the server's reuse detection and revoke the whole session
//   family, which is the GP2 sign-out bug this rule fixes (F2).
// - The app signs out only on `REFRESH_TOKEN_INVALID`, `REFRESH_TOKEN_REUSED` or
//   `ACCOUNT_DELETION_PENDING`. Any other failure is thrown for the caller to show.
// - Reads retry up to 3 attempts on network errors, 5xx, 429 and `IDEMPOTENCY_IN_PROGRESS`,
//   with backoff, jitter and `Retry-After`. Writes default to one attempt: the outbox (§7)
//   owns their retries, over days if it has to.
// - `426` raises the blocking Update required state; `503` starts the outage clock, except
//   `COACH_UNAVAILABLE`: the coach's model being down is not Carefity being down (prd/05 §15).
//
// Everything with a side effect (fetch, the session, the clock) is injected, so the tests run
// the real logic against a fake server.
import Constants from 'expo-constants';
import { fetch as expoFetch } from 'expo/fetch';

import { ApiError, NetworkError, REFRESH_CODES, SIGN_OUT_CODES, backoffMs, isRetryable, toApiError } from './errors';
import { newId } from './ids';
import { type DeviceInfo, type SessionStore, type Tokens, createSecureSession, deviceInfo } from './session';
import { useApiStatus } from './status';

export type FetchLike = (url: string, init: RequestInit) => Promise<Response>;
export type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
export type Query = Record<string, string | number | boolean | null | undefined>;

export interface RequestOptions {
  query?: Query;
  /** A JSON body, or FormData for multipart uploads. */
  body?: unknown;
  /** The key of the logical operation; reused across this call's retries. */
  idempotencyKey?: string;
  /** Defaults: 3 for GET, 1 for writes (the outbox retries those). */
  maxAttempts?: number;
  /** Defaults: 15 s for reads, 20 s for writes (prd/02 §13). */
  timeoutMs?: number;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export interface ClientEvents {
  signedOut(code: string): void;
  upgradeRequired(details: Record<string, unknown>): void;
  serviceAvailable(up: boolean): void;
}

export interface ClientDeps {
  baseUrl: string;
  fetch: FetchLike;
  session: SessionStore;
  device: () => Promise<DeviceInfo>;
  events: ClientEvents;
  sleep?: (ms: number) => Promise<void>;
  random?: () => number;
}

export interface ApiClient {
  request<T>(method: Method, path: string, options?: RequestOptions): Promise<T>;
  get<T>(path: string, options?: RequestOptions): Promise<T>;
  /** Refresh now, sharing a refresh already under way. */
  refresh(): Promise<void>;
  /** The raw response for streaming (`sse.ts`), after the same headers and auth handling. */
  open(method: Method, path: string, options?: RequestOptions): Promise<Response>;
  readonly session: SessionStore;
}

const MUTATING: ReadonlySet<Method> = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

/** `/auth/*` and `/webhooks/*` take no idempotency key (prd/02 §2.2). */
function needsIdempotencyKey(method: Method, path: string): boolean {
  return MUTATING.has(method) && !/^\/v1\/(auth|webhooks)\//.test(path);
}

function buildUrl(baseUrl: string, path: string, query?: Query): string {
  const url = `${baseUrl.replace(/\/$/, '')}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value != null) params.append(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export function createApiClient(deps: ClientDeps): ApiClient {
  // Called unbound: on the web `expo/fetch` is the browser's `fetch`, which throws "Illegal
  // invocation" when called as a method of another object (`deps.fetch(...)`).
  const send = deps.fetch;
  const sleep = deps.sleep ?? defaultSleep;
  const random = deps.random ?? Math.random;
  let refreshing: Promise<void> | null = null;

  async function signOut(code: string): Promise<void> {
    await deps.session.clear();
    deps.events.signedOut(code);
  }

  async function doRefresh(): Promise<void> {
    const refreshToken = await deps.session.refreshToken();
    if (!refreshToken) throw new ApiError({ status: 401, code: 'UNAUTHORIZED', message: 'Not signed in' });
    const device = await deps.device();
    let res: Response;
    try {
      res = await send(buildUrl(deps.baseUrl, '/v1/auth/refresh'), {
        method: 'POST',
        headers: baseHeaders(device, { 'Content-Type': 'application/json' }),
        body: JSON.stringify({ refresh_token: refreshToken, device_id: device.id }),
      });
    } catch (cause) {
      throw new NetworkError('The session refresh did not reach the server', cause);
    }
    const text = await res.text();
    if (!res.ok) {
      const error = toApiError(res.status, res.headers, text);
      if (SIGN_OUT_CODES.has(error.code)) await signOut(error.code);
      throw error;
    }
    await deps.session.save(JSON.parse(text) as Tokens);
  }

  function refresh(): Promise<void> {
    refreshing ??= doRefresh().finally(() => {
      refreshing = null;
    });
    return refreshing;
  }

  function baseHeaders(device: DeviceInfo, extra: Record<string, string> = {}): Record<string, string> {
    return {
      Accept: 'application/json',
      'X-App-Version': device.appVersion,
      'X-Platform': device.platform,
      'X-Device-Id': device.id,
      'X-Request-Id': newId(),
      ...extra,
    };
  }

  async function open(method: Method, path: string, options: RequestOptions = {}): Promise<Response> {
    const device = await deps.device();
    const maxAttempts = options.maxAttempts ?? (method === 'GET' ? 3 : 1);
    const timeoutMs = options.timeoutMs ?? (method === 'GET' ? 15_000 : 20_000);
    const idempotencyKey = needsIdempotencyKey(method, path) ? (options.idempotencyKey ?? newId()) : undefined;
    const isForm = typeof FormData !== 'undefined' && options.body instanceof FormData;
    const body = options.body === undefined ? undefined : isForm ? (options.body as FormData) : JSON.stringify(options.body);

    let attempt = 0;
    let refreshed = false;
    for (;;) {
      attempt += 1;
      const token = deps.session.accessToken();
      const headers = baseHeaders(device, {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
        ...(body !== undefined && !isForm ? { 'Content-Type': 'application/json' } : {}),
        ...options.headers,
      });

      let failure: ApiError | NetworkError;
      const timeout = new AbortController();
      const timer = setTimeout(() => timeout.abort(), timeoutMs);
      const forward = () => timeout.abort();
      options.signal?.addEventListener('abort', forward);
      try {
        const res = await send(buildUrl(deps.baseUrl, path, options.query), {
          method, headers, body, signal: timeout.signal,
        });
        if (res.ok) {
          deps.events.serviceAvailable(true);
          return res;
        }
        failure = toApiError(res.status, res.headers, await res.text());
      } catch (cause) {
        if (options.signal?.aborted) throw cause;
        failure = new NetworkError(`${method} ${path} failed before a response`, cause);
      } finally {
        clearTimeout(timer);
        options.signal?.removeEventListener('abort', forward);
      }

      if (failure instanceof ApiError) {
        if (failure.status === 426) {
          deps.events.upgradeRequired(failure.details);
          throw failure;
        }
        // No token at all is the cold start: the access token lives in memory only, so the
        // refresh token in the keychain restores the session.
        if (failure.status === 401 && REFRESH_CODES.has(failure.code) && !refreshed) {
          refreshed = true;
          // Only refresh if nobody has since: a request sent with an already-replaced token
          // just retries with the new one.
          if (deps.session.accessToken() === token) await refresh();
          attempt -= 1; // the retry after a refresh is not a failed attempt
          continue;
        }
        if (SIGN_OUT_CODES.has(failure.code)) {
          await signOut(failure.code);
          throw failure;
        }
        if (failure.status === 503 && failure.code !== 'COACH_UNAVAILABLE') deps.events.serviceAvailable(false);
      }

      if (attempt >= maxAttempts || !isRetryable(failure)) throw failure;
      await sleep(backoffMs(attempt, failure instanceof ApiError ? failure.retryAfter : null, random));
    }
  }

  async function request<T>(method: Method, path: string, options: RequestOptions = {}): Promise<T> {
    const res = await open(method, path, options);
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  return {
    request,
    get: (path, options) => request('GET', path, options),
    refresh,
    open,
    session: deps.session,
  };
}

/**
 * The local backend in development, on the computer running Metro: a phone on Expo Go can't
 * reach `localhost`, so this uses the address the phone loaded the bundle from (port 8000).
 * Under `expo start --tunnel` that address is the tunnel's; set `EXPO_PUBLIC_API_URL` then.
 */
export function devApiUrl(hostUri: string | null | undefined): string | null {
  const host = hostUri?.split(':')[0];
  return host ? `http://${host}:8000` : null;
}

/** The base URL: `EXPO_PUBLIC_API_URL`, or the local backend in development. */
export const API_URL =
  process.env.EXPO_PUBLIC_API_URL ?? (__DEV__ ? devApiUrl(Constants.expoConfig?.hostUri) : null) ?? 'http://localhost:8000';

/** The app's client: expo/fetch, the keychain session, and the global status store. */
export const api = createApiClient({
  baseUrl: API_URL,
  fetch: expoFetch as unknown as FetchLike,
  session: createSecureSession(),
  device: deviceInfo,
  events: {
    signedOut: (code) => useApiStatus.getState().setSignedOut(code),
    upgradeRequired: (details) =>
      useApiStatus.getState().setUpgradeRequired({
        storeUrl: typeof details.store_url === 'string' ? details.store_url : null,
        minVersion: typeof details.min_version === 'string' ? details.min_version : null,
      }),
    serviceAvailable: (up) => useApiStatus.getState().setUnavailable(!up),
  },
});

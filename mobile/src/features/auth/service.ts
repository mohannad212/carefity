// Signing up, logging in and out (prd/08 §2, prd/02 §4.4). The screens collect a draft; this
// file talks to `/v1/auth/*` and turns the answers into what the screens show.
//
// - **One register call** carries everything: name, email, password, birth date, the three
//   required consents at the document versions `/meta/config` names, the device, time zone and
//   locale. Nothing is stored on the server for someone under 18, so the phone refuses first.
// - **A retried register** (the first one landed but its response was lost) gets
//   `409 EMAIL_TAKEN`; the account it made is ours, so we log in with the same credentials
//   (prd/02 §4.4). Only if that fails is the email really someone else's.
// - **Sign-out** deletes this account's data on the phone: the session in the keychain, the
//   query cache and the offline database.
import type { QueryClient } from '@tanstack/react-query';

import type { ApiClient } from '@/api/client';
import { ApiError, NetworkError } from '@/api/errors';
import type { MetaConfig } from '@/api/endpoints';
import type { DeviceInfo, Tokens } from '@/api/session';

export const ADULT_AGE = 18;
export const REQUIRED_CONSENTS = ['terms', 'privacy', 'health_data'] as const;
export type RequiredConsent = (typeof REQUIRED_CONSENTS)[number];
export const MIN_PASSWORD_LENGTH = 10;

export interface SignUpDraft {
  displayName: string;
  email: string;
  password: string;
  /** `YYYY-MM-DD`. */
  birthDate: string;
  /** The document version agreed to, per purpose. */
  consents: Partial<Record<RequiredConsent, string>>;
}

export interface AuthDeps {
  client: ApiClient;
  device(): Promise<DeviceInfo>;
  timeZone(): string;
  locale(): string;
}

interface SessionOut extends Tokens {
  user_id: string;
}

async function deviceBody(deps: AuthDeps) {
  const d = await deps.device();
  return { id: d.id, platform: d.platform, app_version: d.appVersion };
}

async function start(deps: AuthDeps, session: SessionOut): Promise<string> {
  await deps.client.session.save(session);
  return session.user_id;
}

export async function logIn(deps: AuthDeps, email: string, password: string): Promise<string> {
  const session = await deps.client.request<SessionOut>('POST', '/v1/auth/login', {
    body: { email: email.trim(), password, device: await deviceBody(deps) },
  });
  return start(deps, session);
}

export async function register(deps: AuthDeps, draft: SignUpDraft): Promise<string> {
  const email = draft.email.trim();
  try {
    const session = await deps.client.request<SessionOut>('POST', '/v1/auth/register', {
      body: {
        email,
        password: draft.password,
        display_name: draft.displayName.trim(),
        birth_date: draft.birthDate,
        consents: draft.consents,
        timezone: deps.timeZone(),
        locale: deps.locale(),
        device: await deviceBody(deps),
      },
    });
    return await start(deps, session);
  } catch (error) {
    if (!(error instanceof ApiError) || error.code !== 'EMAIL_TAKEN') throw error;
    try {
      return await logIn(deps, email, draft.password);
    } catch (loginError) {
      // Not our earlier attempt: the email belongs to an existing account.
      if (loginError instanceof ApiError && loginError.code === 'INVALID_CREDENTIALS') throw error;
      throw loginError;
    }
  }
}

/** Always "sent" from the user's view, so it never reveals whether an email has an account. */
export async function forgotPassword(deps: AuthDeps, email: string): Promise<void> {
  await deps.client.request('POST', '/v1/auth/password/forgot', { body: { email: email.trim() } });
}

export interface SignOutDeps {
  client: ApiClient;
  queryClient: QueryClient;
  clearCache(queryClient: QueryClient): Promise<void>;
  stopOffline(): Promise<void>;
}

/** End the session on the server if we can, then delete everything of it on the phone. */
export async function signOut(deps: SignOutDeps, { tellServer = true } = {}): Promise<void> {
  if (tellServer) {
    try {
      // The server ends this session's token family, found from the access token.
      if (await deps.client.session.refreshToken()) await deps.client.request('POST', '/v1/auth/logout');
    } catch {
      // Offline or already ended: the local sign-out below is what matters.
    }
  }
  await deps.client.session.clear();
  await deps.stopOffline();
  await deps.clearCache(deps.queryClient);
}

// ---- rules the phone checks before sending ----

/** Whole years between a `YYYY-MM-DD` birth date and `today` (local calendar). */
export function ageOn(birthDate: string, today: Date): number {
  const [y, m, d] = birthDate.split('-').map(Number) as [number, number, number];
  let age = today.getFullYear() - y;
  if (today.getMonth() + 1 < m || (today.getMonth() + 1 === m && today.getDate() < d)) age -= 1;
  return age;
}

/** A real calendar date from typed day, month and year, as `YYYY-MM-DD`, or null. */
export function parseBirthDate(day: string, month: string, year: string, today: Date): string | null {
  if (![day, month, year].every((p) => /^\d+$/.test(p.trim()))) return null;
  const [d, m, y] = [Number(day), Number(month), Number(year)];
  if (year.trim().length !== 4 || y < today.getFullYear() - 120) return null;
  const date = new Date(y, m - 1, d);
  if (date.getFullYear() !== y || date.getMonth() !== m - 1 || date.getDate() !== d || date > today) return null;
  return `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
}

export function looksLikeEmail(email: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
}

/** The versions the server expects for each required consent, from `/meta/config`. */
export function requiredVersions(config: Pick<MetaConfig, 'legal'>): Record<RequiredConsent, string> | null {
  const out: Partial<Record<RequiredConsent, string>> = {};
  for (const p of REQUIRED_CONSENTS) {
    const version = config.legal[p];
    if (!version) return null;
    out[p] = version;
  }
  return out as Record<RequiredConsent, string>;
}

// ---- errors → what the screen shows ----

export type AuthField = 'email' | 'password' | 'displayName' | 'birthDate' | 'consents';

export interface AuthProblem {
  /** The field the message belongs under, or null for a message above the button. */
  field: AuthField | null;
  /** An i18n key under `auth.error`. */
  key: string;
  params?: Record<string, string | number>;
}

const SERVER_FIELDS: Record<string, AuthField> = {
  email: 'email', password: 'password', display_name: 'displayName', birth_date: 'birthDate',
};

export function describeAuthError(error: unknown): AuthProblem {
  if (error instanceof NetworkError) return { field: null, key: 'network' };
  if (!(error instanceof ApiError)) return { field: null, key: 'generic' };
  switch (error.code) {
    case 'INVALID_CREDENTIALS':
      return { field: null, key: 'invalidCredentials' };
    case 'EMAIL_TAKEN':
      return { field: 'email', key: 'emailTaken' };
    case 'WEAK_PASSWORD': {
      const rules = (error.details.rules_failed as string[] | undefined) ?? [];
      return { field: 'password', key: rules.includes('too_common') ? 'passwordCommon' : 'passwordShort', params: { min: MIN_PASSWORD_LENGTH } };
    }
    case 'AGE_RESTRICTED':
      return { field: 'birthDate', key: 'ageRestricted' };
    case 'RATE_LIMITED':
    case 'TOO_MANY_ATTEMPTS':
      return { field: null, key: 'rateLimited', params: { minutes: Math.max(1, Math.ceil((error.retryAfter ?? 60) / 60)) } };
    case 'ACCOUNT_DELETION_PENDING':
      return { field: null, key: 'deletionPending' };
    case 'VALIDATION_ERROR': {
      const fields = (error.details.fields as { field: string }[] | undefined) ?? [];
      const first = fields[0]?.field ?? '';
      if (first.startsWith('consents.')) return { field: 'consents', key: 'consentsOutdated' };
      const field = SERVER_FIELDS[first.replace(/^body\./, '')];
      return field ? { field, key: `invalid.${field}` } : { field: null, key: 'generic' };
    }
    default:
      return { field: null, key: 'generic' };
  }
}

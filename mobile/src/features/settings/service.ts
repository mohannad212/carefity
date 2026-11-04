// Settings actions (prd/08 §3, prd/02 §5.2). Screens call these, never the API.
//
// - **Profile:** `PATCH /me` carries the `row_version` it was edited from; if another device
//   changed the account meanwhile, the newer copy is read and the change applied once more.
// - **Consents:** one `PUT /me/consents/{purpose}` per switch, at the document version
//   `/meta/config` names. Withdrawing `images_train` deletes the photos kept for training, so
//   the server asks for confirmation first (`CONFIRMATION_REQUIRED`).
// - **Delete account:** re-authenticate with the password (`POST /auth/reauth`), then
//   `DELETE /me` with that one-use token; the phone is then wiped like a sign-out (prd/08 §4.6).
import type { QueryClient } from '@tanstack/react-query';

import { type ApiClient, api } from '@/api/client';
import { ApiError } from '@/api/errors';
import { type Consents, type Deletion, type Me, type PatchMe, type Reauth, fetchers, keys } from '@/api/endpoints';

export type ProfileChange = Omit<PatchMe, 'row_version'>;

export async function updateMe(queryClient: QueryClient, change: ProfileChange, client: ApiClient = api): Promise<Me> {
  const send = (rowVersion: number) =>
    client.request<Me>('PATCH', '/v1/me', { body: { ...change, row_version: rowVersion }, maxAttempts: 2 });
  let me = queryClient.getQueryData<Me>(keys.me) ?? (await fetchers.me(client));
  let updated: Me;
  try {
    updated = await send(me.user.row_version);
  } catch (error) {
    if (!(error instanceof ApiError && error.code === 'VERSION_CONFLICT')) throw error;
    me = await fetchers.me(client);
    updated = await send(me.user.row_version);
  }
  queryClient.setQueryData(keys.me, updated);
  return updated;
}

/** Thrown when withdrawing needs the user to confirm that the matching data is deleted. */
export class NeedsConfirmation extends Error {}

export async function setConsent(
  queryClient: QueryClient,
  purpose: string,
  granted: boolean,
  documentVersion: string,
  confirmDelete = false,
  client: ApiClient = api,
): Promise<Consents> {
  let consents: Consents;
  try {
    consents = await client.request<Consents>('PUT', `/v1/me/consents/${encodeURIComponent(purpose)}`, {
      body: { granted, document_version: documentVersion, confirm_delete: confirmDelete }, maxAttempts: 2,
    });
  } catch (error) {
    if (error instanceof ApiError && error.code === 'CONFIRMATION_REQUIRED') throw new NeedsConfirmation(error.message);
    throw error;
  }
  queryClient.setQueryData(keys.consents, consents);
  queryClient.setQueryData<Me>(keys.me, (me) =>
    me ? { ...me, consents: Object.fromEntries(Object.entries(consents).map(([k, v]) => [k, v.granted])) } : me,
  );
  return consents;
}

/** Re-authenticate and request deletion. Wrong password: `ApiError` `INVALID_CREDENTIALS`. */
export async function deleteAccount(password: string, client: ApiClient = api): Promise<Deletion> {
  const { reauth_token } = await client.request<Reauth>('POST', '/v1/auth/reauth', { body: { password } });
  return client.request<Deletion>('DELETE', '/v1/me', { headers: { 'X-Reauth-Token': reauth_token }, maxAttempts: 2 });
}

/** A store subscription keeps renewing after the account is gone unless it's cancelled in the store. */
export function hasRenewingSubscription(me: Me | undefined): boolean {
  const e = me?.entitlement;
  return !!e && e.tier !== 'free' && e.will_renew !== false && (e.source === 'app_store' || e.source === 'play_store');
}

/** Where a subscription is cancelled (prd/08 §4.5). */
export const STORE_SUBSCRIPTIONS = {
  ios: 'https://apps.apple.com/account/subscriptions',
  android: 'https://play.google.com/store/account/subscriptions',
} as const;

// Who is signed in, as the navigation sees it, and the sign-up draft between its three screens.
// The draft lives in memory only (it holds the password) and is wiped once the account exists
// or the user backs out to Welcome.
import type { QueryClient } from '@tanstack/react-query';
import { create } from 'zustand';

import { api } from '@/api/client';
import { clearCache } from '@/api/queryClient';
import { deviceInfo } from '@/api/session';
import { useApiStatus } from '@/api/status';
import { timeZone } from '@/format/dates';
import { deviceLocale } from '@/i18n';
import { startOffline, stopOffline } from '@/offline';

import { type AuthDeps, type AuthProblem, type SignUpDraft, signOut } from './service';

export type AuthStatus = 'restoring' | 'signedOut' | 'signedIn';

const EMPTY_DRAFT: SignUpDraft = { displayName: '', email: '', password: '', birthDate: '', consents: {} };

interface AuthState {
  status: AuthStatus;
  /** Why the last session ended, when it wasn't the user's choice (a sign-out code). */
  notice: string | null;
  draft: SignUpDraft;
  /** A register error that belongs on an earlier screen (e.g. the email, shown on Sign up). */
  problem: AuthProblem | null;
  setProblem(problem: AuthProblem | null): void;
  setStatus(status: AuthStatus): void;
  setNotice(notice: string | null): void;
  updateDraft(patch: Partial<SignUpDraft>): void;
  resetDraft(): void;
}

export const useAuth = create<AuthState>((set) => ({
  status: 'restoring',
  notice: null,
  draft: EMPTY_DRAFT,
  problem: null,
  setProblem: (problem) => set({ problem }),
  setStatus: (status) => set({ status }),
  setNotice: (notice) => set({ notice }),
  updateDraft: (patch) => set((s) => ({ draft: { ...s.draft, ...patch } })),
  resetDraft: () => set({ draft: EMPTY_DRAFT, problem: null }),
}));

/** The real dependencies of `service.ts`. */
export const authDeps: AuthDeps = { client: api, device: deviceInfo, timeZone, locale: deviceLocale };

/**
 * At launch: a refresh token in the keychain means a returning user, signed in at once and
 * offline too (the access token is refreshed on the first request, S2). The server can still
 * end the session; that arrives through `useApiStatus.signedOutReason`.
 */
export async function restoreSession(queryClient: QueryClient): Promise<void> {
  // A keychain that can't be read must not leave the app on a blank screen: start signed out.
  const token = await api.session.refreshToken().catch(() => null);
  if (token) await signedIn(queryClient);
  else useAuth.getState().setStatus('signedOut');
}

/** After a register or log in has saved the session. */
export async function signedIn(queryClient: QueryClient): Promise<void> {
  useAuth.getState().resetDraft();
  useAuth.getState().setNotice(null);
  useApiStatus.getState().setSignedOut(null);
  useAuth.getState().setStatus('signedIn');
  await startOffline(queryClient);
}

/** The user chose to sign out (Settings), or the server ended the session. */
export async function endSession(queryClient: QueryClient, reason: string | null = null): Promise<void> {
  await signOut({ client: api, queryClient, clearCache, stopOffline }, { tellServer: reason == null });
  useAuth.getState().setNotice(reason);
  useAuth.getState().setStatus('signedOut');
}

/** Follow sign-outs the API client discovers (S2: only the three sign-out codes). */
export function followServerSignOut(queryClient: QueryClient): () => void {
  return useApiStatus.subscribe((state, prev) => {
    const reason = state.signedOutReason;
    if (reason && reason !== prev.signedOutReason && useAuth.getState().status === 'signedIn') {
      void endSession(queryClient, reason);
    }
  });
}

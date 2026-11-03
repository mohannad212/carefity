// App-wide states the API client discovers and the UI reacts to (prd/08 §6.1): the app is too
// old (426, a blocking screen), the service has been down for over 10 seconds (a quiet banner),
// or the session ended (back to Login, with a notice after a reuse).
import { create } from 'zustand';

export const UNAVAILABLE_BANNER_AFTER_MS = 10_000;

export interface UpgradeRequired {
  storeUrl: string | null;
  minVersion: string | null;
}

interface ApiStatus {
  upgradeRequired: UpgradeRequired | null;
  unavailableSince: number | null;
  signedOutReason: string | null;
  setUpgradeRequired(value: UpgradeRequired): void;
  setUnavailable(down: boolean, now?: number): void;
  setSignedOut(code: string | null): void;
}

export const useApiStatus = create<ApiStatus>((set, get) => ({
  upgradeRequired: null,
  unavailableSince: null,
  signedOutReason: null,
  setUpgradeRequired: (value) => set({ upgradeRequired: value }),
  setUnavailable: (down, now = Date.now()) => {
    const since = get().unavailableSince;
    if (down && since == null) set({ unavailableSince: now });
    if (!down && since != null) set({ unavailableSince: null });
  },
  setSignedOut: (code) => set({ signedOutReason: code }),
}));

/** Show the "service unavailable" banner only once an outage has lasted 10 seconds. */
export function showUnavailableBanner(unavailableSince: number | null, now: number = Date.now()): boolean {
  return unavailableSince != null && now - unavailableSince >= UNAVAILABLE_BANNER_AFTER_MS;
}

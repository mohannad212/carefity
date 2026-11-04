// Product analytics through PostHog (prd/08 §11, prd/12 L4, PR-5, PR-8).
//
// - **Consent first in the EEA, UK and Switzerland:** PostHog isn't even created until the
//   `analytics` consent is granted. Elsewhere it runs unless the user switched it off in
//   Settings. A device whose region is unknown is treated as in the EEA.
// - **The allowlist** (`allowlist.ts`) checks every event; anything not listed is dropped and
//   never reaches PostHog.
// - **No identity beyond the user id**, no autocapture, no session replay, no lifecycle events.
// - Without `EXPO_PUBLIC_POSTHOG_KEY` (development, tests, until the project exists) nothing is
//   created and nothing is sent.
import { type Checked, type Props, checkEvent } from './allowlist';

/** EU and EEA members, the UK and Switzerland, as ISO 3166 region codes. */
export const CONSENT_REGIONS: ReadonlySet<string> = new Set([
  'AT', 'BE', 'BG', 'HR', 'CY', 'CZ', 'DK', 'EE', 'FI', 'FR', 'DE', 'GR', 'HU', 'IE', 'IT', 'LV', 'LT', 'LU', 'MT',
  'NL', 'PL', 'PT', 'RO', 'SK', 'SI', 'ES', 'SE', 'IS', 'LI', 'NO', 'GB', 'CH',
]);

/**
 * Whether analytics may run. `consent` is the `analytics` consent: true granted, false
 * withdrawn, undefined never answered.
 */
export function analyticsAllowed(region: string | null | undefined, consent: boolean | undefined): boolean {
  const needsConsent = !region || CONSENT_REGIONS.has(region.toUpperCase());
  return needsConsent ? consent === true : consent !== false;
}

/** The part of the PostHog client this wrapper uses. */
export interface AnalyticsClient {
  capture(event: string, properties?: Props): unknown;
  screen(name: string, properties?: Props): unknown;
  identify(distinctId: string): unknown;
  register(properties: Props): unknown;
  reset(): unknown;
  optOut(): unknown;
}

export interface AnalyticsState {
  region: string | null;
  consent: boolean | undefined;
  userId: string | null;
  common: Props;
}

export class Analytics {
  private client: AnalyticsClient | null = null;
  private allowed = false;
  readonly rejected: { event: string; reason: string }[] = [];

  constructor(private readonly create: (() => AnalyticsClient) | null) {}

  /** Whether a PostHog client exists (PR-8: none before consent where consent is needed). */
  get initialised(): boolean {
    return this.client != null;
  }

  /** Apply the current consent, region and user; creates or retires the client. */
  update(state: AnalyticsState): void {
    this.allowed = analyticsAllowed(state.region, state.consent);
    if (!this.allowed) {
      if (this.client) {
        this.client.optOut();
        this.client.reset();
        this.client = null;
      }
      return;
    }
    if (!this.client && this.create) this.client = this.create();
    if (!this.client) return;
    const common = checkEvent('$screen', state.common); // common properties are allowed on every event
    if (common.ok) this.client.register(common.props);
    if (state.userId) this.client.identify(state.userId);
  }

  track(event: string, props: Props = {}): Checked {
    const checked = checkEvent(event, props);
    if (!checked.ok) {
      this.rejected.push({ event, reason: checked.reason });
      if (__DEV__) console.warn(`[analytics] dropped ${event}: ${checked.reason}`);
      return checked;
    }
    if (this.allowed && this.client) {
      if (event === '$screen') this.client.screen(String(props.$screen_name));
      else this.client.capture(event, checked.props);
    }
    return checked;
  }

  /** Sign-out: forget the user on this phone. */
  signOut(): void {
    this.client?.reset();
  }
}

function createPostHog(): AnalyticsClient | null {
  const key = process.env.EXPO_PUBLIC_POSTHOG_KEY;
  if (!key) return null;
  // Loaded only when there is a key and analytics is allowed: nothing of PostHog runs before.
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { PostHog } = require('posthog-react-native') as typeof import('posthog-react-native');
  return new PostHog(key, {
    host: process.env.EXPO_PUBLIC_POSTHOG_HOST ?? 'https://eu.i.posthog.com',
    captureAppLifecycleEvents: false,
    enableSessionReplay: false,
  }) as unknown as AnalyticsClient;
}

export const analytics = new Analytics(process.env.EXPO_PUBLIC_POSTHOG_KEY ? () => createPostHog()! : null);

export const track = (event: string, props?: Props) => analytics.track(event, props);

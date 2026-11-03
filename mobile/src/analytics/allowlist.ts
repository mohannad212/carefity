// What may be sent to product analytics (prd/13 §5, prd/08 §11, PR-5). Every event and every
// property, with its type, is listed here; anything else is rejected before it leaves the
// phone. Health values are never listed (weights, calories, macros, food names, chat text,
// free text), and string values must look like codes (`photo`, `ios`, `2026-W45`), never prose,
// so a food name can't slip in under an allowed property.

export type PropType = 'string' | 'number' | 'boolean';
export type Props = Record<string, string | number | boolean>;

/** Sent with every event. */
export const COMMON: Record<string, PropType> = {
  platform: 'string',
  app_version: 'string',
  tier: 'string',
  has_lidar: 'boolean',
  has_arcore_depth: 'boolean',
  unit_system: 'string',
  signup_week: 'string',
  store_country: 'string',
};

export const EVENTS: Record<string, Record<string, PropType>> = {
  // Account
  signup_started: { method: 'string' },
  signup_completed: { method: 'string' },
  login_completed: { method: 'string' },
  // Onboarding
  onboarding_step_completed: { step: 'string' },
  onboarding_completed: { used_chat: 'boolean', used_form: 'boolean', minutes_bucket: 'string' },
  plan_generated: { kind: 'string' },
  // Logging
  meal_logged: { source: 'string', item_count: 'number', used_fallback: 'boolean', depth_source: 'string',
                 portion_adjusted: 'boolean', taps: 'number' },
  meal_log_failed: { reason_code: 'string' },
  barcode_scanned: { found: 'boolean' },
  food_search_performed: { results_bucket: 'string' },
  weight_logged: { source: 'string' },
  // Coach
  coach_message_sent: { tier: 'string' },
  coach_reply_completed: { latency_bucket: 'string', tool_rounds: 'number' },
  coach_quota_hit: {},
  coach_feedback_given: { kind: 'string' },
  // Upgrade and billing
  upgrade_prompt_shown: { surface: 'string', trigger: 'string' },
  upgrade_prompt_dismissed: { surface: 'string', trigger: 'string' },
  paywall_viewed: { trigger: 'string', offering: 'string' },
  trial_started: { product: 'string' },
  purchase_completed: { product: 'string', period: 'string' },
  restore_completed: {},
  // Ads
  rewarded_ad_offered: { feature: 'string' },
  rewarded_ad_started: { feature: 'string' },
  // Training
  workout_started: { planned: 'boolean' },
  workout_completed: { sets_bucket: 'string', duration_bucket: 'string' },
  pr_achieved: {},
  // Body
  inbody_uploaded: { file_type: 'string' },
  inbody_confirmed: { fields_corrected: 'number' },
  checkin_started: {},
  checkin_completed: {},
  checkin_photo_rejected: { reason: 'string' },
  // Notifications
  notification_permission_answered: { granted: 'boolean' },
  notification_opened: { template_key: 'string' },
  // Data
  export_requested: {},
  // Screen views (prd/08 §11): the route name only, never its parameters.
  $screen: { $screen_name: 'string' },
};

/** A code, not prose: letters, digits and `_ - . :`, up to 40 characters. */
const CODE = /^[A-Za-z0-9_.:-]{1,40}$/;

export type Checked = { ok: true; props: Props } | { ok: false; reason: string };

export function checkEvent(event: string, props: Props = {}): Checked {
  const allowed = EVENTS[event];
  if (!allowed) return { ok: false, reason: `unknown event ${event}` };
  for (const [key, value] of Object.entries(props)) {
    const type = allowed[key] ?? COMMON[key];
    if (!type) return { ok: false, reason: `property ${key} is not allowlisted for ${event}` };
    if (typeof value !== type) return { ok: false, reason: `property ${key} must be a ${type}` };
    if (type === 'string' && !CODE.test(value as string)) return { ok: false, reason: `property ${key} is not a code` };
    if (type === 'number' && !Number.isFinite(value)) return { ok: false, reason: `property ${key} is not a finite number` };
  }
  return { ok: true, props };
}

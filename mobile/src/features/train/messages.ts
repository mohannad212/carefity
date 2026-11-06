// What a failed plan build means for the user: what is missing, why no plan fits, or "try again".
import type { TFunction } from 'i18next';

import { ApiError } from '@/api/errors';

import { PlanNotReady } from './service';

const FIELDS = ['profile', 'height_cm', 'weight'] as const;

export function planErrorText(t: TFunction, error: unknown): string {
  if (error instanceof ApiError && error.code === 'PROFILE_REQUIRED') {
    const missing = (error.details.missing as string[] | undefined) ?? [];
    const names = FIELDS.filter((f) => missing.includes(f)).map((f) => t(`train.missingField.${f}`));
    if (names.length > 0) return t('train.missing', { fields: names.join(', ') });
  }
  if (error instanceof ApiError && error.code === 'PLAN_VALIDATION_FAILED') {
    const violations = (error.details.violations as { message?: string }[] | undefined) ?? [];
    const reason = violations.find((v) => v.message)?.message;
    if (reason) return t('train.invalid', { reason });
  }
  if (error instanceof PlanNotReady) return t('train.notReady');
  return t('train.buildError');
}

// The engine's target notes (backend/app/engine/core/energy.py, targets.py) are codes, some with a
// `:detail` suffix. Each known code has a sentence; an unknown one is left out rather than shown raw.
const TARGET_NOTES = new Set([
  'activity_level_raised_for_training_days',
  'weight_loss_not_allowed:restriction',
  'weight_loss_not_allowed:bmi_below_18_5',
  'weight_loss_not_allowed:target_below_bmi_20',
  'rate_from_target_date',
  'target_date_too_soon',
  'deficit_capped_at_25_percent',
  'recomp_not_recommended:suggest_lose_fat',
  'recomp_not_recommended:suggest_build_muscle',
  'raised_to_floor',
  'floor_adjusted',
]);

export function targetNoteText(t: TFunction, code: string): string | null {
  if (!TARGET_NOTES.has(code)) return null;
  return t(`train.notes.${code.replace(':', '__')}`);
}

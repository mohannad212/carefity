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

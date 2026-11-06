import { canRetry, photoProblem } from '@/features/log/photoProblem';

describe('photoProblem', () => {
  it('sorts the server codes', () => {
    expect(photoProblem('NO_FOOD_DETECTED')).toBe('no_food');
    expect(photoProblem('IMAGE_TOO_BLURRY')).toBe('unclear');
    expect(photoProblem('INFERENCE_UNAVAILABLE')).toBe('busy');
    expect(photoProblem('NETWORK')).toBe('offline');
    expect(photoProblem(null)).toBe('offline');
    expect(photoProblem('VALIDATION_ERROR')).toBe('other');
  });

  it('never offers "Try again" for a photo the server judged unusable', () => {
    expect(canRetry('no_food')).toBe(false);
    expect(canRetry('unclear')).toBe(false);
    expect(canRetry('other')).toBe(true);
  });
});

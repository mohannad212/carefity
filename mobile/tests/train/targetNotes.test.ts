import i18n from '@/i18n';
import fs from 'node:fs';
import path from 'node:path';

import { targetNoteText } from '@/features/train/messages';

const t = i18n.t.bind(i18n);

describe('targetNoteText', () => {
  it('turns the recomp code into a sentence, not the raw code', () => {
    expect(targetNoteText(t, 'recomp_not_recommended:suggest_lose_fat')).toBe(
      'At your current weight, losing fat first will work better than body recomposition.',
    );
  });

  it('leaves out a code it does not know rather than showing it raw', () => {
    expect(targetNoteText(t, 'some_future_code')).toBeNull();
  });

  // Every code the engine can emit has a sentence (a new backend code fails here, not on a phone).
  it('has a sentence for every note the engine emits', () => {
    const core = path.resolve(__dirname, '../../../backend/app/engine/core');
    const energy = fs.readFileSync(path.join(core, 'energy.py'), 'utf8');
    const targets = fs.readFileSync(path.join(core, 'targets.py'), 'utf8');
    const codes = [
      ...[...energy.matchAll(/notes\.append\("([a-z_0-9]+)"\)/g)].map((m) => m[1] ?? ''),
      ...[...energy.matchAll(/return [^\n]*"(rate_from_target_date|target_date_too_soon)"/g)].map((m) => m[1] ?? ''),
      ...['restriction', 'bmi_below_18_5', 'target_below_bmi_20'].map((r) => `weight_loss_not_allowed:${r}`),
      ...['lose_fat', 'build_muscle'].map((g) => `recomp_not_recommended:suggest_${g}`),
      ...(targets.includes('"floor_adjusted"') ? ['floor_adjusted'] : []),
    ];
    expect(codes.length).toBeGreaterThanOrEqual(9);
    for (const code of codes) {
      const text = targetNoteText(t, code);
      expect({ code, text: text && !text.includes('train.notes') ? 'ok' : text }).toEqual({ code, text: 'ok' });
    }
  });
});

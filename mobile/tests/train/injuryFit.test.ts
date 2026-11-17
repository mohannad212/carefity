import { activeInjuries, injuryFit } from '@/features/train/injuryFit';

const squat = { contraindicated_regions: ['knee', 'hip', 'lower_back'] };

it('a moderate or severe injury blocks, a mild one only cautions (the engine rule)', () => {
  expect(injuryFit(squat, [{ body_region: 'knee', severity: 'moderate', resolved_on: null }]))
    .toEqual({ blocked: ['knee'], mild: [] });
  expect(injuryFit(squat, [{ body_region: 'knee', severity: 'mild', resolved_on: null }]))
    .toEqual({ blocked: [], mild: ['knee'] });
  expect(injuryFit(squat, [{ body_region: 'wrist', severity: 'severe', resolved_on: null }]))
    .toEqual({ blocked: [], mild: [] });
});

it('resolved injuries stop counting from their resolved date', () => {
  const injuries = [{ body_region: 'knee', severity: 'severe', resolved_on: '2026-11-17' },
                    { body_region: 'hip', severity: 'severe', resolved_on: '2026-11-20' },
                    { body_region: 'ankle', severity: 'mild', resolved_on: null }];
  expect(activeInjuries(injuries, '2026-11-17').map((i) => i.body_region)).toEqual(['hip', 'ankle']);
});

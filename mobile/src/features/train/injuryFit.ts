// Which of the user's injuries an exercise loads, by the same rule the plan engine uses
// (backend app/engine/core/selection.py): a **moderate or severe** injury in one of the
// exercise's contraindicated regions rules it out; a **mild** one keeps it, with a caution.
// Resolved injuries (resolved_on today or earlier) don't count.
import type { LibraryExercise, Schemas } from '@/api/endpoints';

type Injury = Pick<Schemas['InjuryOut'], 'body_region' | 'severity' | 'resolved_on'>;

export interface InjuryFit {
  /** Regions with a moderate or severe injury that this exercise loads: hide it. */
  blocked: string[];
  /** Regions with a mild injury that this exercise loads: show it, with a caution. */
  mild: string[];
}

export function activeInjuries(injuries: readonly Injury[] | undefined, today: string): Injury[] {
  return (injuries ?? []).filter((i) => i.resolved_on == null || i.resolved_on > today);
}

export function injuryFit(exercise: Pick<LibraryExercise, 'contraindicated_regions'>, injuries: readonly Injury[]): InjuryFit {
  const loads = new Set(exercise.contraindicated_regions);
  const hit = (mild: boolean) => [...new Set(injuries
    .filter((i) => loads.has(i.body_region) && (i.severity === 'mild') === mild)
    .map((i) => i.body_region))];
  return { blocked: hit(false), mild: hit(true) };
}

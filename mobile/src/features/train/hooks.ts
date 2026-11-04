// Local reads as queries, so screens re-render when the session on this phone changes (the
// train service invalidates this key after every change).
import { useQuery } from '@tanstack/react-query';

import { keys } from '@/api/endpoints';
import { currentOffline } from '@/offline';
import { doneSessionIds } from '@/offline/workouts';

import { activeWorkout } from './service';

export function useActiveWorkout() {
  return useQuery({ queryKey: keys.activeWorkout, queryFn: activeWorkout, staleTime: Infinity, networkMode: 'always' });
}

/** Plan sessions finished on any device, including ones still waiting to sync. */
export function useDoneSessions() {
  return useQuery({ queryKey: [...keys.activeWorkout, 'done'], queryFn: async () => doneSessionIds((await currentOffline()).db),
                    staleTime: Infinity, networkMode: 'always' });
}

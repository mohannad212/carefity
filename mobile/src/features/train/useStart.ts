// Start (or resume) a session from Today or Train and open the session screen.
import { useNavigation } from '@react-navigation/native';
import { useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';

import type { PlanSession } from '@/api/endpoints';

import { startWorkout } from './service';

export function useStartSession() {
  const navigation = useNavigation();
  const queryClient = useQueryClient();
  return useCallback(async (session: PlanSession | null) => {
    await startWorkout(queryClient, session);
    navigation.navigate('Workout');
  }, [navigation, queryClient]);
}

// TanStack Query: the cache for everything read from the API (prd/08 §6.2).
//
// - **Foreground:** queries marked `refetchOnWindowFocus` refetch when the app returns to the
//   foreground, through AppState (React Native has no window focus).
// - **Online:** NetInfo drives TanStack's online state, so paused queries resume.
// - **Persisted:** only `me`, `config`, today's `day`, and what a workout needs offline (the
//   training profile, the active plan and exercise progress) go to AsyncStorage, so the app
//   opens on real numbers before the network answers and a session can start on a plane. The health data in it is protected by the OS
//   app sandbox and removed on sign-out and account deletion (prd/08 §4.6).
import AsyncStorage from '@react-native-async-storage/async-storage';
import NetInfo from '@react-native-community/netinfo';
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister';
import { type Query, QueryClient, focusManager, onlineManager } from '@tanstack/react-query';
import { AppState, Platform } from 'react-native';

import { localDate } from '@/format/dates';

export const PERSIST_KEY = 'carefity.query-cache';
/** Bump when a persisted response's shape changes, so an old cache is dropped, not misread. */
export const PERSIST_BUSTER = 'v1';

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // The client already retries reads up to 3 attempts (client.ts); don't multiply them.
        retry: false,
        refetchOnWindowFocus: false,
        gcTime: 24 * 60 * 60 * 1000, // as long as the persisted cache, or it's dropped on restore
      },
      mutations: { retry: false },
    },
  });
}

const PERSISTED_ROOTS = new Set(['me', 'config', 'profile', 'plan', 'exercise-progress']);

/** Which queries survive a restart: `me`, `config`, today's `day` and the training reads. */
export function shouldPersist(query: Pick<Query, 'queryKey' | 'state'>, today: string = localDate()): boolean {
  if (query.state.status !== 'success') return false;
  const [root, arg] = query.queryKey;
  if (root === 'plan') return arg === 'active';
  return PERSISTED_ROOTS.has(root as string) || (root === 'day' && arg === today);
}

export const persister = createAsyncStoragePersister({ storage: AsyncStorage, key: PERSIST_KEY });

export const persistOptions = {
  persister,
  buster: PERSIST_BUSTER,
  maxAge: 24 * 60 * 60 * 1000,
  dehydrateOptions: { shouldDehydrateQuery: (query: Query) => shouldPersist(query) },
};

/** Wire the foreground and network state into TanStack Query. Call once at startup. */
export function connectQueryLifecycle(): () => void {
  focusManager.setEventListener((setFocused) => {
    const sub = AppState.addEventListener('change', (state) => {
      if (Platform.OS !== 'web') setFocused(state === 'active');
    });
    return () => sub.remove();
  });
  onlineManager.setEventListener((setOnline) =>
    NetInfo.addEventListener((state) => setOnline(state.isConnected !== false)),
  );
  return () => {
    focusManager.setEventListener(() => () => undefined);
    onlineManager.setEventListener(() => () => undefined);
  };
}

/** On sign-out or deletion: drop every cached response, in memory and on disk. */
export async function clearCache(client: QueryClient): Promise<void> {
  client.clear();
  await AsyncStorage.removeItem(PERSIST_KEY);
}


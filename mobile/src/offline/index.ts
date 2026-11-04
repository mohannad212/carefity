// The offline runtime on the phone: the database, the outbox on the app's API client, the meal
// photo queue, the sync engine on AppState and NetInfo, and the query cache kept in step with
// what the server confirms (a `PUT /meals` response carries the new day summary, so Today
// updates without a refetch, prd/08 §6.2).
import NetInfo from '@react-native-community/netinfo';
import type { QueryClient } from '@tanstack/react-query';
import { AppState } from 'react-native';

import { api } from '@/api/client';
import { type Day, type DaySummary, type Meal, keys } from '@/api/endpoints';
import { deletePhotoFile, recognisePhoto } from '@/api/recognitions';
import { track } from '@/analytics/posthog';
import { workoutSaved } from '@/features/train/store';

import { type SqlDb, appDb } from './db';
import { Outbox } from './outbox';
import { removePending } from './pending';
import { PhotoQueue } from './photos';
import { SyncEngine, pullChanges } from './sync';

export interface Offline {
  db: SqlDb;
  outbox: Outbox;
  photos: PhotoQueue;
  engine: SyncEngine;
}

let runtime: Promise<Offline> | null = null;

/** A meal write the server confirmed: write it into that day's cached query. */
export function applyToCache(queryClient: QueryClient, response: unknown, deletedId?: string): void {
  const saved = response as { meal?: Meal; day_summary?: DaySummary } | undefined;
  if (saved?.meal && saved.day_summary) {
    const { meal, day_summary } = saved;
    queryClient.setQueryData<Day>(keys.day(meal.local_date), (day) =>
      day ? { ...day, summary: day_summary, meals: [...day.meals.filter((m) => m.id !== meal.id), meal] } : day,
    );
  }
  if (deletedId) {
    queryClient.setQueriesData<Day>({ queryKey: ['day'] }, (day) =>
      day ? { ...day, meals: day.meals.filter((m) => m.id !== deletedId) } : day,
    );
    void queryClient.invalidateQueries({ queryKey: ['day'] }); // the summary comes from the server
  }
  void queryClient.invalidateQueries({ queryKey: keys.meals });
}

export function startOffline(queryClient: QueryClient): Promise<Offline> {
  runtime ??= (async () => {
    const db = await appDb();
    let engine: SyncEngine | null = null;
    const outbox = new Outbox({
      db,
      client: api,
      onEnqueued: () => engine?.kick(),
      events: {
        applied: (op, response) => {
          if (op.entity === 'workout') {
            const finished = op.method === 'PUT' && !!op.body && (JSON.parse(op.body) as { ended_at?: string | null }).ended_at != null;
            if (workoutSaved(response, finished).length > 0 && finished) track('pr_achieved', {});
            void queryClient.invalidateQueries({ queryKey: keys.activeWorkout }); // sessions done
            if (finished || op.method === 'DELETE') {
              void queryClient.invalidateQueries({ queryKey: keys.exerciseProgress });
              void queryClient.invalidateQueries({ queryKey: keys.activePlan }); // the next loads
            }
            return;
          }
          applyToCache(queryClient, response, op.method === 'DELETE' ? op.entity_id : undefined);
          if (op.entity === 'meal') {
            void removePending(db, op.entity_id).then(() => queryClient.invalidateQueries({ queryKey: keys.pendingMeals }));
          }
        },
        conflict: () => void queryClient.invalidateQueries({ queryKey: keys.pendingMeals }),
        failed: () => void queryClient.invalidateQueries({ queryKey: keys.pendingMeals }),
      },
    });
    const photos = new PhotoQueue({
      db,
      recognise: (photo) => recognisePhoto(photo),
      deleteFile: deletePhotoFile,
      onChange: () => void queryClient.invalidateQueries({ queryKey: keys.photos }),
    });
    await photos.recover();
    // Waiting photos are recognised on the same triggers as the outbox flush (foreground,
    // network back, every 15 minutes), before the pull.
    engine = new SyncEngine(outbox, async () => {
      await photos.process();
      await pullChanges(db, api);
    });
    engine.start({
      onForeground: (listener) => {
        const sub = AppState.addEventListener('change', (state) => listener(state === 'active'));
        return () => sub.remove();
      },
      onConnectivity: (listener) => NetInfo.addEventListener((s) => listener(s.isConnected !== false)),
      setInterval: (fn, ms) => setInterval(fn, ms),
      clearInterval: (handle) => clearInterval(handle as ReturnType<typeof setInterval>),
    });
    return { db, outbox, photos, engine };
  })();
  return runtime;
}

/** The running offline runtime; screens only exist while signed in, when it has started. */
export function currentOffline(): Promise<Offline> {
  if (!runtime) return Promise.reject(new Error('The offline runtime has not started'));
  return runtime;
}

/** Unsynced changes on this phone, for the sign-out warning. */
export async function unsyncedChanges(): Promise<number> {
  if (!runtime) return 0;
  const { outbox } = await runtime;
  const health = await outbox.health();
  return health.pending + health.conflicts + health.failed;
}

/** Sign-out: stop syncing and delete everything of this account on the phone (prd/08 §4.6). */
export async function stopOffline(): Promise<void> {
  if (!runtime) return;
  const { outbox, photos, engine } = await runtime;
  runtime = null;
  engine.stop();
  await outbox.clear();
  await photos.clear();
}

// Local reads as queries, so screens re-render when the photo queue or the pending meals change
// (the offline runtime invalidates these keys).
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { keys } from '@/api/endpoints';
import { currentOffline } from '@/offline';
import { pendingMeals } from '@/offline/pending';

export function usePhotos() {
  return useQuery({ queryKey: keys.photos, queryFn: async () => (await currentOffline()).photos.list(), staleTime: Infinity,
                    networkMode: 'always' });
}

export function usePhoto(photoId: string) {
  return useQuery({ queryKey: [...keys.photos, photoId], queryFn: async () => (await currentOffline()).photos.get(photoId),
                    staleTime: Infinity, networkMode: 'always' });
}

export function usePendingMeals(date: string) {
  return useQuery({ queryKey: [...keys.pendingMeals, date], queryFn: async () => pendingMeals((await currentOffline()).db, date),
                    staleTime: Infinity, networkMode: 'always' });
}

/** `value`, once it has stopped changing for `ms`. */
export function useDebounced<T>(value: T, ms = 250): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

// The demo frames: which media keys get a URL, and the credit line the CC BY-SA drawings need.
import React from 'react';
import '@/i18n';
import { render, screen } from '@testing-library/react-native';

import { API_URL } from '@/api/client';
import { ExerciseDemo, demoFrameUrl } from '@/features/train/ExerciseDemo';
import { ThemeProvider } from '@/theme';

const base = API_URL.replace(/\/$/, '');

it('builds frame URLs for free-exercise-db and wger keys only', () => {
  expect(demoFrameUrl('fedb/Pushups', 0)).toBe(`${base}/v1/exercise-media/fedb/Pushups/0.jpg`);
  expect(demoFrameUrl('wger/1003', 1)).toBe(`${base}/v1/exercise-media/wger/1003/1.jpg`);
  expect(demoFrameUrl('other/1', 0)).toBeNull();
  expect(demoFrameUrl(null, 0)).toBeNull();
});

const demo = async (mediaKey: string) => render(
  <ThemeProvider scheme="light"><ExerciseDemo mediaKey={mediaKey} name="Kettlebell deadlift" /></ThemeProvider>,
);

it('credits a wger drawing under the demo', async () => {
  await demo('wger/1003');
  expect(screen.getByTestId('exercise-demo')).toBeTruthy();
  expect(screen.getByText('Drawing: wger.de, CC BY-SA 4.0')).toBeTruthy();
});

it('shows no credit for public-domain frames', async () => {
  await demo('fedb/Pushups');
  expect(screen.getByTestId('exercise-demo')).toBeTruthy();
  expect(screen.queryByText(/wger/)).toBeNull();
});

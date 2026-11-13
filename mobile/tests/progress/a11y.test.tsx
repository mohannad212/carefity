// Accessibility of the Progress screens (prd/08 §8; M7 S7 G7): every control at least 44 pt and
// every text able to grow to 200%, on Progress (weight, InBody, the latest check-in), the
// check-in flow, InBody upload, review and results, and the comparison.
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { CheckinScreen } from '@/features/progress/checkin/CheckinScreen';
import { CompareScreen } from '@/features/progress/compare/CompareScreen';
import { InBodyDetailScreen } from '@/features/progress/inbody/InBodyDetailScreen';
import { InBodyReviewScreen } from '@/features/progress/inbody/InBodyReviewScreen';
import { InBodyUploadScreen } from '@/features/progress/inbody/InBodyUploadScreen';
import { ProgressScreen } from '@/features/progress/ProgressScreen';
import { ThemeProvider } from '@/theme';

import { textScaling, touchTargets } from '../components/helpers';

const photo = (id: string, view: string) => ({ id: `${id}${view}`, view, url: `https://a.test/${id}${view}`, thumb_url: `https://a.test/t${id}${view}`,
  width: 1200, height: 1600, face_redacted: true, landmarks: null, created_at: '' });
const checkin = (id: string, n: number, date: string) => ({ id, sequence_no: n, local_date: date, status: 'complete', missing_views: [],
  taken_at: `${date}T08:00:00Z`, photos: { front: photo(id, 'front'), side: photo(id, 'side'), back: photo(id, 'back') } });
const mockData = {
  checkins: [checkin('c1', 1, '2026-09-01'), checkin('c2', 2, '2026-11-01')],
  reading: {
    id: 'r1', confirmed: true, confirmed_at: null, corrected_fields: [], device_model: 'InBody 570', extracted: {},
    fields_needing_review: ['percent_body_fat'], keep_source: false, local_date: '2026-11-12', measured_at: '', notes: [],
    row_version: 1, segmental: null, source: 'photo', validation_flags: [], weight_mismatch: false,
    explainers: { weight_kg: 'Your weight on the scale at the time of the test.' },
    values: { weight_kg: 80, skeletal_muscle_mass_kg: 36, body_fat_mass_kg: 16, percent_body_fat: 20, lean_body_mass_kg: 64,
      total_body_water_l: 47, ecw_tbw_ratio: 0.38, visceral_fat_level: 6, bmr_kcal: 1752, inbody_score: 80 },
  },
};

jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { user: { unit_system: 'metric' }, consents: {}, entitlement: { tier: 'pro' },
    usage: [{ feature: 'inbody_extract', used: 0, limit: 1, bonus: 0, resets_at: '2026-12-01T00:00:00Z' }] } }),
  useConfig: () => ({ data: { legal: { body_photos_store: 'v1' } } }),
  useConsents: () => ({ data: { body_photos_store: { granted: true } } }),
}));
jest.mock('@/features/progress/checkin/service', () => ({
  ...jest.requireActual('@/features/progress/checkin/service'),
  latestCheckin: async () => mockData.checkins[1],
  pickPhoto: async (source: string) => ({ uri: 'file:///p.jpg', source }),
  createCheckin: async () => ({ id: 'c3', photos: {} }),
  uploadPhoto: async () => ({ ok: false, rejection: { reason: 'pose_invalid', checks: ['step_closer', 'arms_away', 'backlit'] } }),
}));
jest.mock('@/features/progress/weight/service', () => {
  const actual = jest.requireActual('@/features/progress/weight/service');
  const e = (d: string, kg: number) => ({ id: d, local_date: d, weight_kg: kg, measured_at: '', source: 'manual', external_id: null, updated_at: '' });
  return { ...actual, fetchWeights: async () => [e('2026-11-01', 80), e('2026-11-05', 79.6), e('2026-11-12', 79.2)] };
});
jest.mock('@/features/progress/inbody/service', () => ({
  ...jest.requireActual('@/features/progress/inbody/service'),
  listConfirmed: async () => [mockData.reading],
  getReading: async () => mockData.reading,
}));
jest.mock('@/features/progress/compare/service', () => ({
  ...jest.requireActual('@/features/progress/compare/service'),
  completeCheckins: async () => mockData.checkins,
  compare: async () => ({ from: mockData.checkins[0], to: mockData.checkins[1],
    alignment: { front: { aspect: 0.75, from: { box: [0.1, 0, 0.9, 1], padded: false }, to: { box: [0.1, 0, 0.9, 1], padded: false } } } }),
}));
jest.mock('@react-navigation/native', () => ({
  ...jest.requireActual('@react-navigation/native'),
  useNavigation: () => ({ navigate: jest.fn() }),
}));
jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true, default: { getItem: async () => null, setItem: async () => undefined },
}));

const nav = { navigate: jest.fn(), addListener: () => () => undefined, goBack: jest.fn(), replace: jest.fn() };
const route = (name: string, params?: object) => ({ key: name, name, params }) as never;
async function show(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  return render(<QueryClientProvider client={client}><ThemeProvider>{ui}</ThemeProvider></QueryClientProvider>);
}

const small = () => touchTargets(screen).filter((t) => t.label !== undefined && (t.height < 44 || (t.width > 0 && t.width < 44)));
const unscalable = () => textScaling(screen).filter((x) => x.allow === false || (typeof x.max === 'number' && x.max < 2));
const check = (controls = 2) => {
  expect(touchTargets(screen).length).toBeGreaterThanOrEqual(controls); // the check found the controls
  expect(textScaling(screen).length).toBeGreaterThan(2);
  expect(small()).toEqual([]);
  expect(unscalable()).toEqual([]);
};

test('Progress: weight, InBody and the latest check-in', async () => {
  await show(<ProgressScreen navigation={nav as never} route={route('Progress')} />);
  await screen.findByText(/Last check-in/);
  await screen.findByText(/Latest reading/);
  check();
});

test('the check-in flow: instructions, and a rejected photo with every fix', async () => {
  await show(<CheckinScreen navigation={nav as never} route={route('Checkin')} />);
  check();
  await act(async () => fireEvent.press(screen.getByLabelText('Take photo')));
  expect(screen.getByText(/can't be used yet/)).toBeTruthy();
  check();
});

test('InBody: upload, review with a flagged field, results', async () => {
  await show(<InBodyUploadScreen navigation={nav as never} route={route('InBodyUpload')} />);
  check();
  await show(<InBodyReviewScreen navigation={nav as never} route={route('InBodyReview', { id: 'r1', sheetUri: 'file:///s.jpg' })} />);
  await screen.findByText('Check your results');
  check();
  await show(<InBodyDetailScreen navigation={nav as never} route={route('InBodyDetail', { id: 'r1' })} />);
  await screen.findByText('InBody results');
  check(1); // the results screen's only control is Done
});

test('comparing check-ins', async () => {
  await show(<CompareScreen navigation={nav as never} route={route('CheckinCompare')} />);
  await screen.findByText('Week 0 → Week 8');
  check();
});

// InBody on the phone (prd/07 §2; M7 S7 G3-G4): upload and the reading job, the allowance,
// reviewing every flagged field (confirm or correct) before confirming, the "Is this your
// report?" prompt, and the results with explainers (Pro: trends; free: a locked note).
import '@/i18n';

import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import type { Reading } from '@/features/progress/inbody/service';
import { InBodyCard } from '@/features/progress/inbody/InBodyCard';
import { InBodyDetailScreen, history } from '@/features/progress/inbody/InBodyDetailScreen';
import { InBodyReviewScreen } from '@/features/progress/inbody/InBodyReviewScreen';
import { InBodyUploadScreen } from '@/features/progress/inbody/InBodyUploadScreen';
import { canConfirm, waitForJob } from '@/features/progress/inbody/service';
import { ThemeProvider } from '@/theme';

const mock = {
  tier: 'free',
  usage: [{ feature: 'inbody_extract', used: 0, limit: 1, bonus: 0, resets_at: '2026-12-01T00:00:00Z' }] as unknown[],
  pdfSupported: true,
  pdf: { uri: 'file:///export.pdf' } as { uri: string } | null | 'tooLarge',
  uploadError: null as unknown,
  job: { status: 'succeeded', error: null } as { status: string; error: { code: string } | null },
  reading: null as unknown as Reading,
  readings: [] as Reading[],
  calls: [] as string[],
};
const mockNav = { replace: jest.fn(), goBack: jest.fn(), navigate: jest.fn() };

jest.mock('@react-navigation/native', () => ({
  ...jest.requireActual('@react-navigation/native'),
  useNavigation: () => mockNav,
}));
jest.mock('@/api/endpoints', () => ({
  ...jest.requireActual('@/api/endpoints'),
  useMe: () => ({ data: { entitlement: { tier: mock.tier }, usage: mock.usage, user: { unit_system: 'metric' } } }),
}));
jest.mock('@/api/client', () => ({
  ...jest.requireActual('@/api/client'),
  api: { request: async (method: string, path: string) => void mock.calls.push(`${method} ${path}`) },
}));
jest.mock('@/features/progress/checkin/service', () => ({
  ...jest.requireActual('@/features/progress/checkin/service'),
  pickPhoto: async (source: string) => ({ uri: 'file:///sheet.jpg', source }),
}));
jest.mock('@/features/progress/inbody/service', () => {
  const actual = jest.requireActual('@/features/progress/inbody/service');
  return {
    ...actual,
    pdfSupported: () => mock.pdfSupported,
    pickPdf: async () => {
      if (mock.pdf === 'tooLarge') throw new actual.PdfTooLarge();
      return mock.pdf;
    },
    uploadSheet: async (uri: string) => {
      mock.calls.push(`upload ${uri}`);
      if (mock.uploadError) throw mock.uploadError;
      return { inbody_id: 'r1', job_id: 'j1' };
    },
    waitForJob: async () => mock.job,
    getReading: async () => mock.reading,
    listConfirmed: async () => mock.readings,
    correct: async (r: Reading, values: Record<string, number>) => {
      mock.calls.push(`patch v${r.row_version} ${JSON.stringify(values)}`);
      mock.reading = { ...r, row_version: r.row_version + 1, values: { ...r.values, ...values } };
      return mock.reading;
    },
    confirm: async (r: Reading, reviewed: string[], keep: boolean) => {
      mock.calls.push(`confirm v${r.row_version} ${reviewed.join(',')} keep=${keep}`);
      return { reading: { ...r, confirmed: true }, targets: null };
    },
  };
});

function reading(over: Partial<Reading> = {}): Reading {
  return {
    id: 'r1', confirmed: false, confirmed_at: null, corrected_fields: [], device_model: 'InBody 570',
    extracted: {}, fields_needing_review: [], keep_source: false, local_date: '2026-11-12',
    measured_at: '2026-11-12T08:00:00Z', notes: [], row_version: 1, segmental: null, source: 'photo',
    validation_flags: [], weight_mismatch: false, explainers: { skeletal_muscle_mass_kg: 'Skeletal muscle mass is the muscle you train.' },
    values: { weight_kg: 80, skeletal_muscle_mass_kg: 36.1, body_fat_mass_kg: 16, percent_body_fat: 20, lean_body_mass_kg: 64,
      total_body_water_l: 47, ecw_tbw_ratio: 0.38, visceral_fat_level: 6, bmr_kcal: 1752, inbody_score: 80 },
    ...over,
  };
}

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
async function show(ui: React.ReactElement) {
  await render(<QueryClientProvider client={client()}><ThemeProvider>{ui}</ThemeProvider></QueryClientProvider>);
}
const press = async (label: string | RegExp) => {
  await act(async () => fireEvent.press(screen.getByLabelText(label)));
};
const disabled = (label: string) => screen.getByLabelText(label).props.accessibilityState?.disabled === true;

beforeEach(() => {
  mock.tier = 'free';
  mock.pdfSupported = true;
  mock.pdf = { uri: 'file:///export.pdf' };
  mock.uploadError = null;
  mock.usage = [{ feature: 'inbody_extract', used: 0, limit: 1, bonus: 0, resets_at: '2026-12-01T00:00:00Z' }];
  mock.job = { status: 'succeeded', error: null };
  mock.reading = reading();
  mock.readings = [];
  mock.calls = [];
  Object.values(mockNav).forEach((f) => f.mockReset());
});

describe('G3: upload and the reading job', () => {
  const upload = () => show(<InBodyUploadScreen navigation={mockNav as never} route={{ key: 'u', name: 'InBodyUpload' } as never} />);

  it('uploads the photo, waits for the job, and opens the review with the local sheet', async () => {
    await upload();
    expect(screen.getByText('0 of 1 this month')).toBeTruthy();
    await press('Take photo');
    expect(mock.calls).toEqual(['upload file:///sheet.jpg']);
    expect(mockNav.replace).toHaveBeenCalledWith('InBodyReview', { id: 'r1', sheetUri: 'file:///sheet.jpg' });
  });

  it('uploads a PDF export from the document picker, and reviews it without an image preview', async () => {
    await upload();
    await press('Choose a PDF');
    expect(mock.calls).toEqual(['upload file:///export.pdf']);
    expect(mockNav.replace).toHaveBeenCalledWith('InBodyReview', { id: 'r1', sheetUri: undefined });
  });

  it('hides the PDF option on a build without the document picker', async () => {
    mock.pdfSupported = false;
    await upload();
    expect(screen.queryByLabelText('Choose a PDF')).toBeNull();
    expect(screen.getByLabelText('Take photo')).toBeTruthy();
  });

  it('does nothing when the document picker is cancelled', async () => {
    mock.pdf = null;
    await upload();
    await press('Choose a PDF');
    expect(mock.calls).toEqual([]);
    expect(mockNav.replace).not.toHaveBeenCalled();
  });

  it('refuses a PDF over 10 MB before uploading it', async () => {
    mock.pdf = 'tooLarge';
    await upload();
    await press('Choose a PDF');
    expect(screen.getByText(/over 10 MB/)).toBeTruthy();
    expect(mock.calls).toEqual([]);
  });

  it('says when the server refuses a PDF for its page count', async () => {
    const { ApiError } = jest.requireActual('@/api/errors');
    mock.uploadError = Object.assign(Object.create(ApiError.prototype), { code: 'VALIDATION_ERROR' });
    await upload();
    await press('Choose a PDF');
    expect(screen.getByText(/5 pages or fewer/)).toBeTruthy();
  });

  it('blocks the PDF button too once the monthly reading is used', async () => {
    mock.usage = [{ feature: 'inbody_extract', used: 1, limit: 1, bonus: 0, resets_at: '2026-12-01T00:00:00Z' }];
    await upload();
    expect(disabled('Choose a PDF')).toBe(true);
  });

  it('says plainly when the photo is not an InBody sheet', async () => {
    mock.job = { status: 'failed', error: { code: 'INBODY_UNREADABLE' } };
    await upload();
    await press('Choose from library');
    expect(screen.getByText(/couldn't read an InBody sheet/)).toBeTruthy();
    expect(mockNav.replace).not.toHaveBeenCalled();
  });

  it('blocks a free user whose monthly reading is used, and says when it resets', async () => {
    mock.usage = [{ feature: 'inbody_extract', used: 1, limit: 1, bonus: 0, resets_at: '2026-12-01T00:00:00Z' }];
    await upload();
    expect(screen.getByText(/next one is available on .*December/)).toBeTruthy();
    expect(disabled('Take photo')).toBe(true);
  });

  it('polls the job at the server pace until it ends', async () => {
    const statuses = ['queued', 'running', 'succeeded'];
    const fake = { get: async () => ({ status: statuses.shift(), poll_after_ms: 1000 }) };
    const sleeps: number[] = [];
    const real = jest.requireActual('@/features/progress/inbody/service') as { waitForJob: typeof waitForJob };
    const job = await real.waitForJob('j1', fake as never, async (ms) => void sleeps.push(ms));
    expect(job.status).toBe('succeeded');
    expect(sleeps).toEqual([1000, 1000]);
  });
});

describe('G3: review and confirm', () => {
  const review = () => show(<InBodyReviewScreen navigation={mockNav as never}
    route={{ key: 'r', name: 'InBodyReview', params: { id: 'r1', sheetUri: 'file:///sheet.jpg' } } as never} />);

  it('cannot confirm until every flagged field is checked; a correction is PATCHed', async () => {
    mock.reading = reading({ fields_needing_review: ['percent_body_fat', 'bmr_kcal'] });
    await review();
    expect(await screen.findByText(/check the 2 highlighted values/)).toBeTruthy();
    expect(screen.getByLabelText('Needs checking: Body fat')).toBeTruthy();
    expect(screen.getByLabelText(/Pinch to zoom/)).toBeTruthy();
    expect(disabled('Confirm results')).toBe(true);

    await act(async () => fireEvent.press(screen.getAllByLabelText('Looks right')[0]!)); // body fat is right
    expect(disabled('Confirm results')).toBe(true); // one flag left
    await press('Correct it');
    await fireEvent.changeText(screen.getByLabelText('Basal metabolic rate as printed'), '17520');
    await press('Save correction');
    expect(screen.getByText('Enter a value between 500 and 4,000.')).toBeTruthy(); // outside the DB range
    await fireEvent.changeText(screen.getByLabelText('Basal metabolic rate as printed'), '1752');
    await press('Save correction');
    expect(disabled('Confirm results')).toBe(false);

    await press('Keep the sheet photo');
    await press('Confirm results');
    expect(mock.calls).toEqual([
      'patch v1 {"bmr_kcal":1752}',
      'confirm v2 percent_body_fat,bmr_kcal keep=true', // the row_version after the PATCH
    ]);
    expect(mockNav.replace).toHaveBeenCalledWith('InBodyDetail', { id: 'r1' });
  });

  it('asks "Is this your report?" when the weight is far from recent weigh-ins', async () => {
    mock.reading = reading({ weight_mismatch: true });
    await review();
    await screen.findByLabelText('Confirm results');
    await press('Confirm results');
    expect(screen.getByText('Is this your report?')).toBeTruthy();
    await press('No, delete it');
    expect(mock.calls).toEqual(['DELETE /v1/inbody/r1']);
    expect(mockNav.goBack).toHaveBeenCalled();
  });

  it('canConfirm needs every flag', () => {
    const r = reading({ fields_needing_review: ['a', 'b'] });
    expect(canConfirm(r, new Set(['a']))).toBe(false);
    expect(canConfirm(r, new Set(['a', 'b']))).toBe(true);
  });
});

describe('G4: the results', () => {
  const detail = () => show(<InBodyDetailScreen navigation={mockNav as never}
    route={{ key: 'd', name: 'InBodyDetail', params: { id: 'r1' } } as never} />);

  it('free: every value with its explainer, and trends locked', async () => {
    mock.reading = reading({ confirmed: true });
    await detail();
    expect(await screen.findByText('36.1 kg')).toBeTruthy();
    expect(screen.getByText('Skeletal muscle mass is the muscle you train.')).toBeTruthy();
    expect(screen.getByText(/Trends across your readings are part of Pro/)).toBeTruthy();
    expect(screen.queryByLabelText(/across \d+ readings/)).toBeNull();
  });

  it('Pro: a trend per value across confirmed readings', async () => {
    mock.tier = 'pro';
    mock.reading = reading({ confirmed: true });
    mock.readings = [reading({ confirmed: true }), reading({ id: 'r0', confirmed: true, local_date: '2026-10-12',
      values: { ...reading().values, skeletal_muscle_mass_kg: 35.2 } })];
    await detail();
    expect(await screen.findByLabelText('Skeletal muscle mass across 2 readings')).toBeTruthy();
    expect(screen.queryByText(/part of Pro/)).toBeNull();
  });

  it('history is oldest first and skips missing values', () => {
    const rs = [{ local_date: '2026-11-12', values: { inbody_score: 80 } }, { local_date: '2026-10-12', values: { inbody_score: null } },
      { local_date: '2026-09-12', values: { inbody_score: 75 } }];
    expect(history(rs, 'inbody_score')).toEqual([['2026-09-12', 75], ['2026-11-12', 80]]);
  });

  it('Progress summarises the latest confirmed reading', async () => {
    mock.readings = [reading({ confirmed: true })];
    await show(<InBodyCard />);
    expect(await screen.findByText(/Latest reading/)).toBeTruthy();
    expect(screen.getByText('20 %')).toBeTruthy();
    await press('See all results');
    expect(mockNav.navigate).toHaveBeenCalledWith('InBodyDetail', { id: 'r1' });
  });
});

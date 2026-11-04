// Building a plan (M5 S9): a free user's starter plan is ready at once; a Pro user's
// personalised plan is a job the app follows (`GET /v1/jobs/{id}`, at the server's
// `poll_after_ms`) before activating it, and gives up after a while or when the job fails.
import '@/i18n';

import { QueryClient } from '@tanstack/react-query';

import { createApiClient } from '@/api/client';
import { keys } from '@/api/endpoints';
import { PLAN_WAIT_MS, PlanNotReady, buildPlan } from '@/features/train/service';

import { memorySession } from '../api/fakeServer';
import { TrainServer } from './trainServer';

function setup(server: TrainServer) {
  const client = createApiClient({
    baseUrl: 'https://api.test',
    fetch: (url, init) => server.fetch(url, init),
    session: memorySession('access-1', 'refresh-1'),
    device: async () => ({ id: 'device-1', platform: 'ios', appVersion: '1.2.0' }),
    events: { signedOut: () => undefined, upgradeRequired: () => undefined, serviceAvailable: () => undefined },
    sleep: async () => undefined,
  });
  let clock = 0;
  const sleeps: number[] = [];
  const sleep = async (ms: number) => { sleeps.push(ms); clock += ms; };
  return { client, sleeps, sleep, now: () => clock, queryClient: new QueryClient() };
}

it('a starter plan: generate, then activate, no waiting', async () => {
  const server = new TrainServer().withPlan();
  server.plan = null;
  const { client, sleeps, sleep, now, queryClient } = setup(server);
  const plan = await buildPlan(queryClient, 'onboarding', client, sleep, now);
  expect(plan.status).toBe('active');
  expect(sleeps).toEqual([]);
  expect(queryClient.getQueryData(keys.activePlan)).toEqual(plan);
});

it('a personalised plan: follows the job at the server pace, then activates', async () => {
  const server = new TrainServer().withPlan();
  server.plan = null;
  server.jobPolls = 3;
  const { client, sleeps, sleep, now, queryClient } = setup(server);
  const plan = await buildPlan(queryClient, 'user_request', client, sleep, now);
  expect(plan.status).toBe('active');
  expect(sleeps).toEqual([2000, 2000, 2000]);
  expect(server.calls.filter((c) => c.path.startsWith('/v1/jobs/'))).toHaveLength(4);
});

it('gives up when the job fails or takes too long, without activating anything', async () => {
  const failing = new TrainServer().withPlan();
  failing.plan = null;
  failing.jobFails = true;
  const a = setup(failing);
  await expect(buildPlan(a.queryClient, 'user_request', a.client, a.sleep, a.now)).rejects.toBeInstanceOf(PlanNotReady);

  const slow = new TrainServer().withPlan();
  slow.plan = null;
  slow.jobPolls = 10_000;
  const b = setup(slow);
  await expect(buildPlan(b.queryClient, 'user_request', b.client, b.sleep, b.now)).rejects.toBeInstanceOf(PlanNotReady);
  expect(b.now()).toBeGreaterThanOrEqual(PLAN_WAIT_MS);
  expect(slow.calls.some((c) => c.path.endsWith('/activate'))).toBe(false);
});

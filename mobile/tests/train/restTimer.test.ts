// The rest timer (prd/08 §4.3): it's an end time with one scheduled notification, so it stays
// right in the background and across restarts; +15 s and Skip move or cancel the notification;
// the in-app haptic fires once, at the end.
import { type Alarm, RestTimer } from '@/features/train/restTimer';

function fakeAlarm() {
  let next = 0;
  const alarm = {
    scheduled: new Map<string, number>(),
    cancelled: [] as string[],
    buzzes: 0,
    allowed: true,
    async schedule(seconds: number) {
      if (!alarm.allowed) return null;
      next += 1;
      alarm.scheduled.set(`n${next}`, seconds);
      return `n${next}`;
    },
    async cancel(id: string) {
      alarm.cancelled.push(id);
      alarm.scheduled.delete(id);
    },
    buzz() {
      alarm.buzzes += 1;
    },
  };
  return alarm satisfies Alarm;
}

const text = { title: 'Rest over', body: 'Next set' };

it('counts down from an end time and buzzes exactly once at the end', async () => {
  let now = 1_000_000;
  const alarm = fakeAlarm();
  const timer = new RestTimer(alarm, text, () => now);
  expect(timer.remaining()).toBeNull();
  await timer.start(90);
  expect([...alarm.scheduled.values()]).toEqual([90]); // the OS plays the sound at the end
  expect(timer.remaining()).toBe(90);
  now += 30_500;
  expect(timer.remaining()).toBe(60); // rounds up: never shows 0 before it is over
  expect(timer.tick()).toBe(false);
  now += 60_000;
  expect(timer.remaining()).toBe(0);
  expect(timer.tick()).toBe(true);
  expect(timer.tick()).toBe(false);
  expect(alarm.buzzes).toBe(1);
});

it('+15 s moves the end and reschedules the notification; Skip cancels it', async () => {
  let now = 0;
  const alarm = fakeAlarm();
  const timer = new RestTimer(alarm, text, () => now);
  await timer.start(60);
  now += 50_000;
  await timer.extend();
  expect(alarm.cancelled).toEqual(['n1']);
  expect([...alarm.scheduled.entries()]).toEqual([['n2', 25]]);
  expect(timer.remaining()).toBe(25);
  await timer.skip();
  expect(alarm.cancelled).toEqual(['n1', 'n2']);
  expect(timer.remaining()).toBeNull();
  expect(timer.tick()).toBe(false);
  expect(alarm.buzzes).toBe(0);
});

it('a new set restarts the rest, replacing the pending notification', async () => {
  const alarm = fakeAlarm();
  const timer = new RestTimer(alarm, text, () => 0);
  await timer.start(90);
  await timer.start(120);
  expect(alarm.cancelled).toEqual(['n1']);
  expect([...alarm.scheduled.values()]).toEqual([120]);
});

it('restored after a restart: the time left is kept, and an end passed while closed does not buzz again', async () => {
  let now = 0;
  const alarm = fakeAlarm();
  const before = new RestTimer(alarm, text, () => now);
  const state = await before.start(90);

  now = 40_000; // the app was killed and opened again 40 s later
  const after = new RestTimer(alarm, text, () => now, state);
  expect(after.remaining()).toBe(50);

  now = 200_000; // reopened after the rest ended: the notification already rang
  const late = new RestTimer(alarm, text, () => now, state);
  expect(late.remaining()).toBe(0);
  expect(late.tick()).toBe(false);
  expect(alarm.buzzes).toBe(0);
});

it('still runs in the app when notifications are not allowed', async () => {
  let now = 0;
  const alarm = fakeAlarm();
  alarm.allowed = false;
  const timer = new RestTimer(alarm, text, () => now);
  const state = await timer.start(30);
  expect(state.notification_id).toBeNull();
  now = 30_000;
  expect(timer.tick()).toBe(true);
  await timer.skip();
  expect(alarm.cancelled).toEqual([]);
});

// When the queue is flushed (prd/08 §7): returning to the foreground, the network coming back,
// right after a local write, and every 15 minutes while the app is open.
import type { Outbox } from '@/offline/outbox';
import { SYNC_INTERVAL_MS, SyncEngine, type SyncSignals } from '@/offline/sync';

function fakeOutbox() {
  return { flush: jest.fn(async () => undefined), wake: jest.fn(async () => undefined), recover: jest.fn(async () => undefined) };
}

function fakeSignals() {
  const fg: ((active: boolean) => void)[] = [];
  const net: ((online: boolean) => void)[] = [];
  const timers = new Map<number, { fn: () => void; ms: number }>();
  let next = 1;
  const signals: SyncSignals = {
    onForeground: (l) => { fg.push(l); return () => fg.splice(fg.indexOf(l), 1); },
    onConnectivity: (l) => { net.push(l); return () => net.splice(net.indexOf(l), 1); },
    setInterval: (fn, ms) => { timers.set(next, { fn, ms }); return next++; },
    clearInterval: (h) => { timers.delete(h as number); },
  };
  return { signals, foreground: (a: boolean) => fg.forEach((l) => l(a)), network: (o: boolean) => net.forEach((l) => l(o)), timers };
}

const settle = () => new Promise((r) => setTimeout(r, 0));

it('syncs at start-up after recovering interrupted sends', async () => {
  const outbox = fakeOutbox();
  const pull = jest.fn(async () => undefined);
  const engine = new SyncEngine(outbox as unknown as Outbox, pull);
  engine.start(fakeSignals().signals);
  await settle();
  expect(outbox.recover).toHaveBeenCalled();
  expect(outbox.flush).toHaveBeenCalledTimes(1);
  expect(pull).toHaveBeenCalledTimes(1);
});

it('syncs on foreground and on reconnect, and pulls after every flush', async () => {
  const outbox = fakeOutbox();
  const pull = jest.fn(async () => undefined);
  const engine = new SyncEngine(outbox as unknown as Outbox, pull);
  const f = fakeSignals();
  engine.start(f.signals);
  await settle();
  f.foreground(true);
  await settle();
  f.network(false);
  f.network(true);
  await settle();
  f.network(true); // still online: not a reconnect
  await settle();
  expect(outbox.wake).toHaveBeenCalledTimes(2);
  expect(outbox.flush).toHaveBeenCalledTimes(3);
  expect(pull).toHaveBeenCalledTimes(3);
});

it('runs every 15 minutes only while the app is open', async () => {
  const outbox = fakeOutbox();
  const engine = new SyncEngine(outbox as unknown as Outbox, async () => undefined);
  const f = fakeSignals();
  engine.start(f.signals);
  expect([...f.timers.values()].map((t) => t.ms)).toEqual([SYNC_INTERVAL_MS]);
  f.foreground(false);
  expect(f.timers.size).toBe(0);
  f.foreground(true);
  expect(f.timers.size).toBe(1);
  engine.stop();
  expect(f.timers.size).toBe(0);
});

it('a local write flushes right away without pulling', async () => {
  const outbox = fakeOutbox();
  const pull = jest.fn(async () => undefined);
  const engine = new SyncEngine(outbox as unknown as Outbox, pull);
  engine.kick();
  await settle();
  expect(outbox.flush).toHaveBeenCalledTimes(1);
  expect(pull).not.toHaveBeenCalled();
});

it('a failing sync is reported, not thrown, so the next trigger tries again', async () => {
  const outbox = fakeOutbox();
  outbox.flush.mockRejectedValueOnce(new Error('offline'));
  const onError = jest.fn();
  const engine = new SyncEngine(outbox as unknown as Outbox, async () => undefined, onError);
  await engine.syncNow();
  await engine.syncNow();
  expect(onError).toHaveBeenCalledTimes(1);
  expect(outbox.flush).toHaveBeenCalledTimes(2);
});

import { afterEach, expect, setSystemTime, test } from "bun:test";

import {
  drainBackgroundTelemetry,
  drainBackgroundTelemetryFor,
  drainBackgroundTelemetryUntil,
  trackBackgroundTelemetry,
} from "./background";

const pendingDeferredReleases = new Set<() => void>();

afterEach(async () => {
  setSystemTime();
  for (const release of [...pendingDeferredReleases]) release();
  await drainBackgroundTelemetry();
});

test("waits for tracked telemetry to settle", async () => {
  const task = deferred();
  trackBackgroundTelemetry(task.promise);
  let drained = false;
  const draining = drainBackgroundTelemetry().then(() => {
    drained = true;
  });

  await Promise.resolve();
  expect(drained).toBe(false);
  task.resolve();

  await draining;
  expect(drained).toBe(true);
});

test("continues draining telemetry added while a drain is in progress", async () => {
  const first = deferred();
  const second = deferred();
  trackBackgroundTelemetry(first.promise);
  const draining = drainBackgroundTelemetry();

  trackBackgroundTelemetry(second.promise);
  first.resolve();
  await Promise.resolve();

  let drained = false;
  void draining.then(() => {
    drained = true;
  });
  await Promise.resolve();
  expect(drained).toBe(false);

  second.resolve();
  await draining;
});

test("bounded drain includes telemetry added before its fixed deadline", async () => {
  setSystemTime(1_000);
  const first = deferred();
  const addedDuringDrain = deferred();
  trackBackgroundTelemetry(first.promise);

  const draining = drainBackgroundTelemetryUntil(1_100);
  trackBackgroundTelemetry(addedDuringDrain.promise);
  first.resolve();
  await Promise.resolve();

  let drained = false;
  void draining.then(() => {
    drained = true;
  });
  await Promise.resolve();
  expect(drained).toBe(false);

  addedDuringDrain.resolve();
  expect(await draining).toEqual({ remainingTaskCount: 0 });
});

test("bounded drain does not extend its deadline for later telemetry", async () => {
  const first = deferred();
  const addedAtDeadline = deferred();
  trackBackgroundTelemetry(first.promise);

  const draining = drainBackgroundTelemetryUntil(Date.now() + 10);
  trackBackgroundTelemetry(addedAtDeadline.promise);
  first.resolve();

  expect(await draining).toEqual({ remainingTaskCount: 1 });
  addedAtDeadline.resolve();
});

test("bounded drain uses elapsed time when the wall clock moves backward", async () => {
  setSystemTime(5_000);
  const task = deferred();
  trackBackgroundTelemetry(task.promise);

  const draining = drainBackgroundTelemetryUntil(5_010);
  setSystemTime(4_900);
  const result = await Promise.race([
    draining,
    Bun.sleep(100).then(() => "timed_out" as const),
  ]);

  expect(result).toEqual({ remainingTaskCount: 1 });
  task.resolve();
});

test("bounded drain returns immediately at an expired deadline", async () => {
  setSystemTime(2_000);
  const task = deferred();
  trackBackgroundTelemetry(task.promise);

  expect(await drainBackgroundTelemetryUntil(2_000)).toEqual({
    remainingTaskCount: 1,
  });
  task.resolve();
});

test("bounded drain returns the hung task count when its deadline arrives", async () => {
  const task = deferred();
  trackBackgroundTelemetry(task.promise);

  expect(await drainBackgroundTelemetryUntil(Date.now() + 10)).toEqual({
    remainingTaskCount: 1,
  });
  task.resolve();
});

test("duration drain is independent of wall-clock movement", async () => {
  setSystemTime(8_000);
  const task = deferred();
  trackBackgroundTelemetry(task.promise);

  const draining = drainBackgroundTelemetryFor(10);
  setSystemTime(80);
  const result = await Promise.race([
    draining,
    Bun.sleep(100).then(() => "timed_out" as const),
  ]);

  expect(result).toEqual({ remainingTaskCount: 1 });
  task.resolve();
});

test("rejected telemetry is removed without rejecting either drain", async () => {
  trackBackgroundTelemetry(Promise.reject(new Error("telemetry failed")));

  expect(await drainBackgroundTelemetryUntil(Date.now() + 1_000)).toEqual({
    remainingTaskCount: 0,
  });
  await expect(drainBackgroundTelemetry()).resolves.toBeUndefined();
});

function deferred(): {
  promise: Promise<void>;
  resolve: () => void;
} {
  let resolvePromise: (() => void) | undefined;
  const promise = new Promise<void>((value) => {
    resolvePromise = value;
  });
  const resolve = (): void => {
    pendingDeferredReleases.delete(resolve);
    resolvePromise?.();
  };
  pendingDeferredReleases.add(resolve);
  return {
    promise,
    resolve,
  };
}

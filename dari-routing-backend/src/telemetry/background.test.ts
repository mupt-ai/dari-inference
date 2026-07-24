import { expect, test } from "bun:test";

import {
  drainBackgroundTelemetry,
  trackBackgroundTelemetry,
} from "./background";

test("waits for tracked telemetry to settle", async () => {
  let release: (() => void) | undefined;
  const task = new Promise<void>((resolve) => {
    release = resolve;
  });
  trackBackgroundTelemetry(task);
  let drained = false;
  const draining = drainBackgroundTelemetry().then(() => {
    drained = true;
  });

  await Promise.resolve();
  expect(drained).toBe(false);
  release?.();

  await draining;
  expect(drained).toBe(true);
});

test("continues draining telemetry added while a drain is in progress", async () => {
  let releaseFirst: (() => void) | undefined;
  let releaseSecond: (() => void) | undefined;
  const first = new Promise<void>((resolve) => {
    releaseFirst = resolve;
  });
  const second = new Promise<void>((resolve) => {
    releaseSecond = resolve;
  });
  trackBackgroundTelemetry(first);
  const draining = drainBackgroundTelemetry();

  trackBackgroundTelemetry(second);
  releaseFirst?.();
  await Promise.resolve();

  let drained = false;
  void draining.then(() => {
    drained = true;
  });
  await Promise.resolve();
  expect(drained).toBe(false);

  releaseSecond?.();
  await draining;
});

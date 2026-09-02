import { expect, test } from "bun:test";
import type { SelectorBackends } from "../strategies/routing";
import {
  drainBackgroundTelemetry,
  trackBackgroundTelemetry,
} from "../telemetry/background";

import {
  createRequestHandler,
  startServer,
  stopServerForShutdown,
} from "./server";

test("shutdown admission rejects new work, including health probes", async () => {
  const handler = createRequestHandler(
    {} as SelectorBackends,
    () => false,
  );
  const response = await handler(new Request("https://routing.test/healthz"));

  expect(response.status).toBe(503);
  expect(await response.json()).toMatchObject({
    error: { code: "server_shutting_down" },
  });
});

test("startServer wires shutdown admission into the live request handler", async () => {
  const previousHttp2 = process.env.DARI_ROUTING_HTTP2;
  delete process.env.DARI_ROUTING_HTTP2;
  const server = startServer(0, {} as SelectorBackends, () => false);

  try {
    if (!("url" in server)) throw new Error("Expected the Bun HTTP server.");
    const response = await fetch(server.url);
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({
      error: { code: "server_shutting_down" },
    });
  } finally {
    if (previousHttp2 === undefined) delete process.env.DARI_ROUTING_HTTP2;
    else process.env.DARI_ROUTING_HTTP2 = previousHttp2;
    await server.stop(true);
  }
});

test("waits for active requests, then makes stop(true) the only stop call", async () => {
  const calls: boolean[] = [];
  let pendingRequests = 1;
  const server = {
    get pendingRequests() {
      return pendingRequests;
    },
    pendingWebSockets: 0,
    async stop(force: boolean) {
      calls.push(force);
    },
  };
  setTimeout(() => {
    pendingRequests = 0;
  }, 10);

  await stopServerForShutdown(server, 100, 1);

  expect(calls).toEqual([true]);
});

test("force-stop settlement precedes background-drain eligibility", async () => {
  const calls: boolean[] = [];
  let cancellationRegistered = false;
  const server = {
    pendingRequests: 1,
    pendingWebSockets: 0,
    async stop(force: boolean) {
      calls.push(force);
      await Bun.sleep(5);
      cancellationRegistered = true;
    },
  };

  await stopServerForShutdown(server, 0, 1);

  expect(calls).toEqual([true]);
  expect(cancellationRegistered).toBe(true);
});

test("Bun force-stop registers stream finalization before draining", async () => {
  let canceled = false;
  let releaseFinalization: (() => void) | undefined;
  const finalization = new Promise<void>((resolve) => {
    releaseFinalization = resolve;
  });
  const server = Bun.serve({
    port: 0,
    fetch() {
      return new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(new Uint8Array([1]));
          },
          cancel() {
            canceled = true;
            trackBackgroundTelemetry(finalization);
          },
        }),
      );
    },
  });
  const response = await fetch(server.url);
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Expected a streaming response body.");

  try {
    await reader.read();
    expect(server.pendingRequests).toBe(1);

    await stopServerForShutdown(server, 0, 1);

    expect(canceled).toBe(true);
    expect(server.pendingRequests).toBe(0);
    let drained = false;
    const draining = drainBackgroundTelemetry().then(() => {
      drained = true;
    });
    await Promise.resolve();
    expect(drained).toBe(false);

    releaseFinalization?.();
    await draining;
  } finally {
    releaseFinalization?.();
    reader.releaseLock();
    await server.stop(true).catch(() => undefined);
    await drainBackgroundTelemetry();
  }
});

test("a rejected force stop is contained after one attempt", async () => {
  const calls: boolean[] = [];
  const originalWarn = console.warn;
  console.warn = () => {};
  try {
    await stopServerForShutdown({
      pendingRequests: 0,
      pendingWebSockets: 0,
      async stop(force: boolean) {
        calls.push(force);
        throw new Error("force stop failed");
      },
    });
  } finally {
    console.warn = originalWarn;
  }

  expect(calls).toEqual([true]);
});

test("a hung force-stop promise cannot consume the drain budget", async () => {
  const calls: boolean[] = [];
  const originalWarn = console.warn;
  console.warn = () => {};
  const startedAtMs = performance.now();
  try {
    await stopServerForShutdown(
      {
        pendingRequests: 0,
        pendingWebSockets: 0,
        stop(force: boolean) {
          calls.push(force);
          return new Promise<void>(() => {});
        },
      },
      0,
      1,
      5,
    );
  } finally {
    console.warn = originalWarn;
  }

  expect(calls).toEqual([true]);
  expect(performance.now() - startedAtMs).toBeLessThan(100);
});

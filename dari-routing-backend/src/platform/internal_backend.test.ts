import { afterEach, expect, test } from "bun:test";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import {
  INTERNAL_BACKEND_TIMEOUT_MS,
  internalBackendFetch,
} from "./internal_backend";

const originalFetch = globalThis.fetch;
const originalAbortSignalTimeout = AbortSignal.timeout;
const originalBaseUrl = process.env.DARI_BACKEND_INTERNAL_URL;
const originalInternalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;

afterEach(() => {
  globalThis.fetch = originalFetch;
  AbortSignal.timeout = originalAbortSignalTimeout;
  restoreEnvironment("DARI_BACKEND_INTERNAL_URL", originalBaseUrl);
  restoreEnvironment("DARI_ROUTING_INTERNAL_TOKEN", originalInternalToken);
});

test("posts JSON to the internal backend with the fixed timeout signal", async () => {
  configureInternalBackend();
  const timeout = new AbortController();
  let timeoutMs: number | undefined;
  AbortSignal.timeout = ((milliseconds: number) => {
    timeoutMs = milliseconds;
    return timeout.signal;
  }) as typeof AbortSignal.timeout;
  let request: { input: string; init?: RequestInit } | undefined;
  const response = Response.json(
    { ok: true },
    { status: 202, headers: { "X-Test-Response": "present" } },
  );
  globalThis.fetch = (async (input, init) => {
    request = { input: String(input), init };
    return response;
  }) as typeof fetch;

  const returned = await internalBackendFetch("/internal/example", {
    amount: 3,
  });
  expect(returned).not.toBe(response);
  expect(returned.status).toBe(202);
  expect(returned.headers.get("x-test-response")).toBe("present");
  expect(await returned.json()).toEqual({ ok: true });
  expect(timeoutMs).toBe(INTERNAL_BACKEND_TIMEOUT_MS);
  expect(request?.input).toBe("https://backend.example.test/internal/example");
  expect(request?.init?.method).toBe("POST");
  expect(request?.init?.body).toBe('{"amount":3}');
  expect(request?.init?.signal).toBe(timeout.signal);
  const headers = new Headers(request?.init?.headers);
  expect(headers.get("accept")).toBe("application/json");
  expect(headers.get("content-type")).toBe("application/json");
  expect(headers.get("x-dari-internal-token")).toBe("internal-secret");
});

test("turns a hung fetch timeout into one stable 503 without retrying by default", async () => {
  configureInternalBackend();
  const timeout = new AbortController();
  AbortSignal.timeout = ((milliseconds: number) => {
    expect(milliseconds).toBe(INTERNAL_BACKEND_TIMEOUT_MS);
    return timeout.signal;
  }) as typeof AbortSignal.timeout;
  let attempts = 0;
  let fetchStarted: (() => void) | undefined;
  const started = new Promise<void>((resolve) => {
    fetchStarted = resolve;
  });
  globalThis.fetch = (async (_input, init) => {
    attempts += 1;
    fetchStarted?.();
    return await new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener(
        "abort",
        () => reject(init.signal?.reason),
        { once: true },
      );
    });
  }) as typeof fetch;

  const request = internalBackendFetch("/internal/hung", { value: true });
  await started;
  timeout.abort(new DOMException("The operation timed out.", "TimeoutError"));
  const error = await request.catch((caught: unknown) => caught);

  expect(attempts).toBe(1);
  expect(error).toBeInstanceOf(HttpError);
  expect(error).toMatchObject({
    status: 503,
    code: "internal_backend_timeout",
    message: "Dari internal backend request timed out.",
  });
});

test("classifies a response body that stalls after successful headers", async () => {
  configureInternalBackend();
  const timeout = new AbortController();
  AbortSignal.timeout = (() => timeout.signal) as typeof AbortSignal.timeout;
  let bodyReadStarted: (() => void) | undefined;
  const started = new Promise<void>((resolve) => {
    bodyReadStarted = resolve;
  });
  let attempts = 0;
  globalThis.fetch = (async (_input, init) => {
    attempts += 1;
    const signal = init?.signal;
    return new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"partial":'));
          signal?.addEventListener(
            "abort",
            () => controller.error(signal.reason),
            { once: true },
          );
        },
        pull() {
          bodyReadStarted?.();
          return new Promise<void>(() => {});
        },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }) as typeof fetch;

  const request = internalBackendFetch("/internal/stalled-body", {});
  await started;
  timeout.abort(new DOMException("The operation timed out.", "TimeoutError"));
  const error = await request.catch((caught: unknown) => caught);

  expect(attempts).toBe(1);
  expect(error).toMatchObject({
    status: 503,
    code: "internal_backend_timeout",
  });
});

test("classifies a stalled body whose read rejects with a different error", async () => {
  configureInternalBackend();
  const timeout = new AbortController();
  AbortSignal.timeout = (() => timeout.signal) as typeof AbortSignal.timeout;
  let bodyReadStarted: (() => void) | undefined;
  const started = new Promise<void>((resolve) => {
    bodyReadStarted = resolve;
  });
  globalThis.fetch = (async (_input, init) => {
    const signal = init?.signal;
    return new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"partial":'));
          // Real runtimes do not hand the signal's reason to the body reader.
          signal?.addEventListener(
            "abort",
            () => controller.error(new TypeError("terminated")),
            { once: true },
          );
        },
        pull() {
          bodyReadStarted?.();
          return new Promise<void>(() => {});
        },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }) as typeof fetch;

  const request = internalBackendFetch("/internal/stalled-body-other-error", {});
  await started;
  timeout.abort(new DOMException("The operation timed out.", "TimeoutError"));
  const error = await request.catch((caught: unknown) => caught);

  expect(error).toBeInstanceOf(HttpError);
  expect(error).toMatchObject({
    status: 503,
    code: "internal_backend_timeout",
  });
});

test("preserves a fast transport failure", async () => {
  configureInternalBackend();
  const timeout = new AbortController();
  AbortSignal.timeout = (() => timeout.signal) as typeof AbortSignal.timeout;
  const transportError = new TypeError("connection refused");
  let attempts = 0;
  globalThis.fetch = (async () => {
    attempts += 1;
    throw transportError;
  }) as unknown as typeof fetch;

  const error = await internalBackendFetch("/internal/fail", {}).catch(
    (caught: unknown) => caught,
  );

  expect(attempts).toBe(1);
  expect(error).toBe(transportError);
});

test("retries a timed-out attempt once when asked and returns the next response", async () => {
  configureInternalBackend();
  const controllers: AbortController[] = [];
  const timeouts: number[] = [];
  AbortSignal.timeout = ((milliseconds: number) => {
    timeouts.push(milliseconds);
    const controller = new AbortController();
    controllers.push(controller);
    return controller.signal;
  }) as typeof AbortSignal.timeout;
  let attempts = 0;
  let firstStarted: (() => void) | undefined;
  const started = new Promise<void>((resolve) => {
    firstStarted = resolve;
  });
  globalThis.fetch = (async (_input, init) => {
    attempts += 1;
    if (attempts === 1) {
      firstStarted?.();
      return await new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener(
          "abort",
          () => reject(init.signal?.reason),
          { once: true },
        );
      });
    }
    return Response.json({ id: "rreq_second" }, { status: 202 });
  }) as typeof fetch;

  const request = internalBackendFetch("/internal/slow", { value: true }, { attempts: 2 });
  await started;
  controllers[0]?.abort(new DOMException("The operation timed out.", "TimeoutError"));
  const response = await request;

  expect(attempts).toBe(2);
  expect(response.status).toBe(202);
  expect(await response.json()).toEqual({ id: "rreq_second" });
  expect(timeouts).toEqual([INTERNAL_BACKEND_TIMEOUT_MS, INTERNAL_BACKEND_TIMEOUT_MS]);
  expect(controllers).toHaveLength(2);
});

test("gives up with the same 503 once every attempt has timed out", async () => {
  configureInternalBackend();
  const controllers: AbortController[] = [];
  AbortSignal.timeout = (() => {
    const controller = new AbortController();
    controllers.push(controller);
    return controller.signal;
  }) as typeof AbortSignal.timeout;
  let attempts = 0;
  globalThis.fetch = (async (_input, init) => {
    attempts += 1;
    const signal = init?.signal;
    queueMicrotask(() =>
      controllers[attempts - 1]?.abort(
        new DOMException("The operation timed out.", "TimeoutError"),
      ),
    );
    return await new Promise<Response>((_resolve, reject) => {
      signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  }) as typeof fetch;

  const error = await internalBackendFetch("/internal/hung", {}, { attempts: 2, retryDelayMs: 1 }).catch(
    (caught: unknown) => caught,
  );

  expect(attempts).toBe(2);
  expect(error).toBeInstanceOf(HttpError);
  expect(error).toMatchObject({ status: 503, code: "internal_backend_timeout" });
});

test("does not retry an HTTP error response", async () => {
  configureInternalBackend();
  AbortSignal.timeout = (() => new AbortController().signal) as typeof AbortSignal.timeout;
  let attempts = 0;
  globalThis.fetch = (async () => {
    attempts += 1;
    return Response.json({ detail: "nope" }, { status: 500 });
  }) as unknown as typeof fetch;

  const response = await internalBackendFetch("/internal/rejected", {}, { attempts: 3 });

  expect(attempts).toBe(1);
  expect(response.status).toBe(500);
});

function configureInternalBackend(): void {
  process.env.DARI_BACKEND_INTERNAL_URL = "https://backend.example.test/";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-secret";
}

function restoreEnvironment(name: string, value: string | undefined): void {
  if (value === undefined) {
    delete process.env[name];
  } else {
    process.env[name] = value;
  }
}

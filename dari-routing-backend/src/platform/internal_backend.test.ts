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

test("turns a hung fetch timeout into one stable 503 without retrying", async () => {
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

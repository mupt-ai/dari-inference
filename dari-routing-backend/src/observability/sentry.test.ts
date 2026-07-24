import { afterEach, expect, test } from "bun:test";
import { Scope, type BunOptions, type ErrorEvent } from "@sentry/bun";

import {
  captureRequestError,
  initSentry,
  sanitizeSentryEvent,
  sanitizedRequestRoute,
  shutdownSentry,
  type SentryClientApi,
} from "./sentry";

afterEach(async () => {
  await shutdownSentry();
});

test("missing or blank DSN keeps Sentry disabled", () => {
  let initialized = false;
  const sdk = fakeSdk({
    onInit() {
      initialized = true;
    },
  });

  expect(initSentry({}, sdk)).toBe(false);
  expect(initSentry({ SENTRY_DSN: "  " }, sdk)).toBe(false);
  expect(initialized).toBe(false);
});

test("Sentry initializes with only runtime error integrations", () => {
  let options: BunOptions | undefined;
  const uncaught: ReturnType<
    SentryClientApi["onUncaughtExceptionIntegration"]
  > = { name: "OnUncaughtException", setupOnce() {} };
  const unhandled: ReturnType<
    SentryClientApi["onUnhandledRejectionIntegration"]
  > = { name: "OnUnhandledRejection", setupOnce() {} };
  const sdk = fakeSdk({
    onInit(value) {
      options = value;
    },
    uncaught,
    unhandled,
  });

  expect(
    initSentry(
      {
        SENTRY_DSN:
          "https://examplePublicKey@o0.ingest.sentry.invalid/0",
        DARI_ENV: "test",
        GIT_SHA: "abc123",
      },
      sdk,
    ),
  ).toBe(true);

  expect(options).toMatchObject({
    dsn: "https://examplePublicKey@o0.ingest.sentry.invalid/0",
    environment: "test",
    release: "abc123",
    sendDefaultPii: false,
    tracesSampleRate: 0,
    integrations: [uncaught, unhandled],
  });
  expect(options?.beforeSend).toBe(sanitizeSentryEvent);
});

test("Sentry event sanitizer removes sensitive request and runtime data", () => {
  const sanitized = sanitizeSentryEvent({
    type: undefined,
    event_id: "evt_1",
    message: "provider echoed a prompt and sk-secretkey12345",
    transaction: "/rtr_secret/chat/completions?token=secret",
    request: {
      method: "POST",
      url: "https://routing.test/rtr_1/chat/completions?api_key=secret",
      headers: {
        authorization: "Bearer secret",
        "x-api-key": "secret",
      },
      cookies: { session: "secret" },
      data: { messages: [{ content: "private prompt" }] },
      query_string: "api_key=secret",
      env: { DARI_ROUTING_SELECTOR_API_KEY: "secret" },
    },
    user: { id: "usr_1", email: "private@example.test" },
    extra: {
      credentials: { provider_keys: { openai: "secret" } },
    },
    breadcrumbs: [
      {
        message: "private prompt",
        data: { authorization: "secret" },
      },
    ],
    tags: {
      service: "dari-routing-backend",
      router_id: "rtr_1",
      unsafe: "secret",
    },
    contexts: {
      routing_request: {
        method: "POST",
        route: "https://routing.test/rtr_1/chat/completions?secret=1",
        router_id: "rtr_1",
        request_id: "req_1",
        source_protocol: "openai_chat",
        status: 500,
        credentials: "secret",
      },
      private_context: {
        prompt: "private prompt",
      },
    },
    exception: {
      values: [
        {
          type: "ProviderError",
          value: "private prompt and provider key",
          stacktrace: {
            frames: [
              {
                filename: "src/runtime/routed_runtime.ts",
                function: "run",
                lineno: 42,
                vars: { apiKey: "secret", payload: "private prompt" },
                context_line: "provider.call(payload, apiKey)",
                pre_context: ["const apiKey = secret"],
                post_context: ["return privatePrompt"],
              },
            ],
          },
          mechanism: {
            type: "generic",
            handled: true,
            data: { authorization: "secret" },
          },
        },
      ],
    },
  } satisfies ErrorEvent);

  expect(sanitized).toEqual({
    type: undefined,
    event_id: "evt_1",
    timestamp: undefined,
    platform: undefined,
    level: undefined,
    environment: undefined,
    release: undefined,
    sdk: undefined,
    modules: undefined,
    fingerprint: undefined,
    tags: {
      service: "dari-routing-backend",
      router_id: "rtr_1",
    },
    contexts: {
      routing_request: {
        method: "POST",
        route: "/:router_id/chat/completions",
        router_id: "rtr_1",
        request_id: "req_1",
        source_protocol: "openai_chat",
        status: 500,
      },
    },
    request: {
      method: "POST",
      url: "/:router_id/chat/completions",
    },
    exception: {
      values: [
        {
          type: "ProviderError",
          value: "Router runtime error",
          stacktrace: {
            frames: [
              {
                filename: "src/runtime/routed_runtime.ts",
                function: "run",
                module: undefined,
                lineno: 42,
                colno: undefined,
                abs_path: undefined,
                in_app: undefined,
                instruction_addr: undefined,
                platform: undefined,
              },
            ],
          },
          mechanism: {
            type: "generic",
            handled: true,
          },
        },
      ],
    },
    message: "Router runtime error",
    logentry: undefined,
  });
  const serialized = JSON.stringify(sanitized);
  for (const secret of [
    "private prompt",
    "secretkey",
    "authorization",
    "provider_keys",
    "private@example.test",
  ]) {
    expect(serialized).not.toContain(secret);
  }
});

test("request errors capture only internal failures with sanitized context", () => {
  const tags: Record<string, string> = {};
  const contexts: Record<string, unknown> = {};
  const captured: unknown[] = [];
  const sdk = fakeSdk({ tags, contexts, captured });
  initSentry(
    { SENTRY_DSN: "https://key@sentry.invalid/1" },
    sdk,
  );
  const request = new Request(
    "https://routing.test/rtr_private/v1/responses?api_key=secret",
    {
      method: "POST",
      headers: { authorization: "Bearer secret" },
    },
  );

  captureRequestError(new Error("not captured"), {
    request,
    routerId: "rtr_private",
    sourceProtocol: "openai_responses",
    status: 400,
  });
  captureRequestError(new Error("expected provider failure"), {
    request,
    routerId: "rtr_private",
    sourceProtocol: "openai_responses",
    status: 502,
  });
  captureRequestError(new Error("captured"), {
    request,
    routerId: "rtr_private",
    requestId: "req_1",
    sourceProtocol: "openai_responses",
    status: 500,
  });

  expect(captured).toHaveLength(1);
  expect(tags).toEqual({
    service: "dari-routing-backend",
    router_id: "rtr_private",
    source_protocol: "openai_responses",
    request_id: "req_1",
  });
  expect(contexts).toEqual({
    routing_request: {
      method: "POST",
      route: "/:router_id/v1/responses",
      router_id: "rtr_private",
      request_id: "req_1",
      source_protocol: "openai_responses",
      status: 500,
    },
  });
});

test("request route sanitizer never preserves query strings or unknown paths", () => {
  expect(
    sanitizedRequestRoute(
      "https://routing.test/rtr_1/messages?authorization=secret",
    ),
  ).toBe("/:router_id/messages");
  expect(
    sanitizedRequestRoute("https://routing.test/private/raw/path?secret=1"),
  ).toBe("/unmatched");
});

function fakeSdk(args: {
  onInit?: (options: BunOptions) => void;
  uncaught?: ReturnType<
    SentryClientApi["onUncaughtExceptionIntegration"]
  >;
  unhandled?: ReturnType<
    SentryClientApi["onUnhandledRejectionIntegration"]
  >;
  tags?: Record<string, string>;
  contexts?: Record<string, unknown>;
  captured?: unknown[];
}): SentryClientApi {
  const withScope: SentryClientApi["withScope"] = <T>(
    scopeOrCallback: Scope | undefined | ((scope: Scope) => T),
    callback?: (scope: Scope) => T,
  ): T => {
    const scope =
      typeof scopeOrCallback === "function"
        ? new Scope()
        : (scopeOrCallback ?? new Scope());
    const activeCallback =
      typeof scopeOrCallback === "function" ? scopeOrCallback : callback;
    if (!activeCallback) {
      throw new Error("withScope callback is required");
    }
    const result = activeCallback(scope);
    const data = scope.getScopeData();
    if (args.tags) Object.assign(args.tags, data.tags);
    if (args.contexts) Object.assign(args.contexts, data.contexts);
    return result;
  };

  return {
    initWithoutDefaultIntegrations(options?: BunOptions) {
      if (options) args.onInit?.(options);
      return undefined;
    },
    onUncaughtExceptionIntegration() {
      return args.uncaught ?? { name: "OnUncaughtException" };
    },
    onUnhandledRejectionIntegration() {
      return args.unhandled ?? { name: "OnUnhandledRejection" };
    },
    withScope,
    captureException(error) {
      args.captured?.push(error);
      return "evt_test";
    },
    async close() {
      return true;
    },
  };
}

import { expect, test } from "bun:test";

import {
  postAnthropic,
  postChat,
  postResponses,
} from "./server_test_fixture";
import { CLAUDE_CODE_CLIENT_HEADERS } from "./server_anthropic_test_support";

function subscriptionUnavailableMessage(provider: string): string {
  return `Your ${provider} subscription is unavailable, and this router's credential fallback is disabled. `
    + "Reconnect it at https://app.dari.dev/credentials, or enable the router credential fallback.";
}

function subscriptionUnavailableFetch(message: string): typeof fetch {
  return (async () =>
    Response.json(
      {
        detail: {
          code: "personal_subscription_unavailable",
          message,
        },
      },
      { status: 424 },
    )) as unknown as typeof fetch;
}

function billingAdmissionDeniedFetch(): typeof fetch {
  return (async () =>
    Response.json(
      {
        detail: {
          code: "concurrency_limited",
          message: "The organization has reached its concurrent request limit.",
          action: "retry_later",
          retry_after_seconds: 1,
        },
      },
      { status: 402 },
    )) as unknown as typeof fetch;
}

test.each([
  [
    "Chat Completions",
    () => postChat({
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
      stream: true,
    }),
  ],
  [
    "Codex Responses",
    () => postResponses({
      model: "dari/routing",
      input: "hello",
      stream: true,
    }),
  ],
])("%s receives an actionable personal subscription error before streaming starts", async (_name, request) => {
  const message = subscriptionUnavailableMessage("OpenAI");
  globalThis.fetch = subscriptionUnavailableFetch(message);

  const response = await request();

  expect(response.status).toBe(424);
  expect(response.headers.get("content-type")).toContain("application/json");
  expect(response.headers.get("x-request-id")).toBeTruthy();
  expect(await response.json()).toEqual({
    error: {
      message,
      type: "invalid_request_error",
      code: "personal_subscription_unavailable",
    },
  });
});

test("Claude Code receives an Anthropic-native personal subscription error before streaming starts", async () => {
  const message = subscriptionUnavailableMessage("Anthropic");
  globalThis.fetch = subscriptionUnavailableFetch(message);

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
      stream: true,
    },
    CLAUDE_CODE_CLIENT_HEADERS,
  );

  expect(response.status).toBe(424);
  expect(response.headers.get("content-type")).toContain("application/json");
  expect(response.headers.get("x-request-id")).toBeTruthy();
  expect(await response.json()).toEqual({
    type: "error",
    error: {
      type: "invalid_request_error",
      message,
      code: "personal_subscription_unavailable",
    },
  });
});

test("Claude Code receives actionable billing admission fields in its native error envelope", async () => {
  globalThis.fetch = billingAdmissionDeniedFetch();

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
    },
    CLAUDE_CODE_CLIENT_HEADERS,
  );

  expect(response.status).toBe(402);
  expect(await response.json()).toEqual({
    type: "error",
    error: {
      type: "invalid_request_error",
      message: "The organization has reached its concurrent request limit.",
      code: "concurrency_limited",
      action: "retry_later",
      retry_after_seconds: 1,
    },
  });
});

test.each([
  [
    "Chat Completions",
    () => postChat({
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    }),
  ],
  [
    "Responses",
    () => postResponses({
      model: "dari/routing",
      input: "hello",
    }),
  ],
])("%s receives structured billing admission fields", async (_name, request) => {
  globalThis.fetch = billingAdmissionDeniedFetch();

  const response = await request();

  expect(response.status).toBe(402);
  expect(await response.json()).toEqual({
    error: {
      message: "The organization has reached its concurrent request limit.",
      type: "invalid_request_error",
      code: "concurrency_limited",
      action: "retry_later",
      retry_after_seconds: 1,
    },
  });
});

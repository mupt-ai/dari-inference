import { expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import {
  postAnthropic,
  postChat,
  postResponses,
  testState,
} from "./server_test_fixture";
import { CLAUDE_CODE_CLIENT_HEADERS } from "./server_anthropic_test_support";

test("DB checkout overload stays a safe busy 503 rather than becoming a 502", async () => {
  // Resolve's database reads throw the pool's busy error.
  globalThis.fetch = (async () => {
    throw new HttpError(503, "Dari is busy. Retry shortly.", "database_pool_exhausted", undefined, { "Retry-After": "1" });
  }) as unknown as typeof fetch;
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(503);
  expect(response.headers.get("retry-after")).toBe("1");
  expect(await response.json()).toMatchObject({ error: { code: "database_pool_exhausted", message: "Dari is busy. Retry shortly." } });
  expect(testState.providerCalls).toHaveLength(0);
});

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

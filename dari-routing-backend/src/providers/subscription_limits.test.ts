import { describe, expect, test } from "bun:test";

import {
  DEFAULT_USAGE_LIMIT_WINDOW_MS,
  detectSubscriptionUsageLimit,
  failureWithSubscriptionUsageLimit,
  retryAfterSeconds,
  subscriptionUsageLimitFromFailure,
  subscriptionUsageLimitMessage,
} from "./subscription_limits";
import { createProviderResponseCapture, type CapturedProviderResponse } from "./response_capture";

const NOW = new Date("2026-09-19T12:00:00Z");
const RESET_SECONDS = Math.floor(NOW.getTime() / 1000) + 3600 * 3;
const FAILURE = { stopReason: "error", errorMessage: "429 rate limit" };

function captured(status: number, headers: Record<string, string>, body = ""): CapturedProviderResponse {
  return { status, headers: new Headers(headers), bodyText: body };
}

describe("detectSubscriptionUsageLimit", () => {
  test("ignores router-owned keys", () => {
    expect(detectSubscriptionUsageLimit({
      provider: "anthropic",
      keySource: "user",
      captured: captured(429, { "anthropic-ratelimit-unified-status": "rejected" }),
      failure: FAILURE,
      now: NOW,
    })).toBeNull();
  });

  test("recognizes a rejected Claude Code unified window with its reset time", () => {
    const limit = detectSubscriptionUsageLimit({
      provider: "anthropic",
      keySource: "subscription",
      captured: captured(429, {
        "anthropic-ratelimit-unified-status": "rejected",
        "anthropic-ratelimit-unified-reset": String(RESET_SECONDS),
        "anthropic-ratelimit-unified-representative-claim": "five_hour",
      }),
      failure: FAILURE,
      now: NOW,
    });
    expect(limit).toEqual({
      oauthProvider: "anthropic_claude_code",
      resetsAt: new Date(RESET_SECONDS * 1000),
      reason: "Claude Code five hour usage limit reached.",
    });
  });

  test("treats an Anthropic 429 without a rejected unified status as transient", () => {
    expect(detectSubscriptionUsageLimit({
      provider: "anthropic",
      keySource: "subscription",
      captured: captured(429, { "anthropic-ratelimit-unified-status": "allowed" }),
      failure: FAILURE,
      now: NOW,
    })).toBeNull();
    expect(detectSubscriptionUsageLimit({
      provider: "anthropic",
      keySource: "subscription",
      captured: captured(529, { "anthropic-ratelimit-unified-status": "rejected" }),
      failure: FAILURE,
      now: NOW,
    })).toBeNull();
  });

  test("falls back to the default window when Anthropic omits the reset", () => {
    const limit = detectSubscriptionUsageLimit({
      provider: "anthropic",
      keySource: "subscription",
      captured: captured(429, { "anthropic-ratelimit-unified-status": "rejected" }),
      failure: FAILURE,
      now: NOW,
    });
    expect(limit?.resetsAt).toEqual(new Date(NOW.getTime() + DEFAULT_USAGE_LIMIT_WINDOW_MS));
  });

  test("recognizes the ChatGPT usage-limit body over SSE", () => {
    const limit = detectSubscriptionUsageLimit({
      provider: "openai-codex",
      keySource: "subscription",
      captured: captured(429, {}, JSON.stringify({
        error: {
          code: "usage_limit_reached",
          message: "You've hit your usage limit.",
          plan_type: "Plus",
          resets_at: RESET_SECONDS,
        },
      })),
      failure: { stopReason: "error", errorMessage: "You have hit your ChatGPT usage limit (plus plan)." },
      now: NOW,
    });
    expect(limit).toEqual({
      oauthProvider: "openai_codex",
      resetsAt: new Date(RESET_SECONDS * 1000),
      reason: "ChatGPT usage limit reached (plus plan).",
    });
  });

  test("ignores a Codex 429 that is not a plan limit", () => {
    expect(detectSubscriptionUsageLimit({
      provider: "openai-codex",
      keySource: "subscription",
      captured: captured(429, {}, JSON.stringify({ error: { code: "slow_down", message: "Too many requests" } })),
      failure: { stopReason: "error", errorMessage: "Too many requests" },
      now: NOW,
    })).toBeNull();
    // A ChatGPT per-minute 429 is transient; holding the subscription would
    // skip a still-valid plan until Mark Available or the default hour.
    expect(detectSubscriptionUsageLimit({
      provider: "openai-codex",
      keySource: "subscription",
      captured: captured(429, {}, JSON.stringify({ error: { code: "rate_limit_exceeded", message: "Too many requests" } })),
      failure: { stopReason: "error", errorMessage: "Too many requests" },
      now: NOW,
    })).toBeNull();
  });

  test("recognizes the Codex WebSocket usage-limit error from its message alone", () => {
    const limit = detectSubscriptionUsageLimit({
      provider: "openai-codex",
      keySource: "subscription",
      captured: undefined,
      failure: { stopReason: "error", errorMessage: "Codex error: usage_limit_reached" },
      now: NOW,
    });
    expect(limit).toEqual({
      oauthProvider: "openai_codex",
      resetsAt: new Date(NOW.getTime() + DEFAULT_USAGE_LIMIT_WINDOW_MS),
      reason: "ChatGPT usage limit reached.",
    });
  });

  test("recognizes the production Codex 502 message after stream normalization", () => {
    const limit = detectSubscriptionUsageLimit({
      provider: "openai-codex",
      keySource: "subscription",
      captured: captured(502, {}, "Bad Gateway"),
      failure: {
        stopReason: "error",
        errorMessage: "Codex error: The usage limit has been reached",
        content: [],
      },
      now: NOW,
    });
    expect(limit).toEqual({
      oauthProvider: "openai_codex",
      resetsAt: new Date(NOW.getTime() + DEFAULT_USAGE_LIMIT_WINDOW_MS),
      reason: "ChatGPT usage limit reached.",
    });
  });
});

test("the failure marker round-trips through the provider message", () => {
  const limit = {
    oauthProvider: "anthropic_claude_code" as const,
    resetsAt: new Date(RESET_SECONDS * 1000),
    reason: "Claude Code five hour usage limit reached.",
  };
  const tagged = failureWithSubscriptionUsageLimit(FAILURE, limit);
  expect(tagged.errorMessage).toBe(FAILURE.errorMessage);
  expect(subscriptionUsageLimitFromFailure(tagged)).toEqual(limit);
  expect(subscriptionUsageLimitFromFailure(FAILURE)).toBeNull();
  expect(subscriptionUsageLimitMessage(limit)).toContain("Claude Code subscription usage limit is reached");
  expect(subscriptionUsageLimitMessage(limit)).toContain(limit.resetsAt.toISOString());
  expect(retryAfterSeconds(limit, NOW)).toBe(3600 * 3);
});

test("the response capture remembers only rejected responses and leaves the body readable", async () => {
  const capture = createProviderResponseCapture();
  const originalFetch = globalThis.fetch;
  const responses = [
    new Response("ok", { status: 200 }),
    new Response(JSON.stringify({ error: { code: "usage_limit_reached" } }), {
      status: 429,
      headers: { "x-test": "1" },
    }),
  ];
  globalThis.fetch = (async () => responses.shift()!) as unknown as typeof globalThis.fetch;
  try {
    await capture.fetch("https://provider.test/a");
    expect(capture.last).toBeUndefined();
    const rejected = await capture.fetch("https://provider.test/b");
    expect(await rejected.text()).toContain("usage_limit_reached");
    expect(capture.last?.status).toBe(429);
    expect(capture.last?.headers.get("x-test")).toBe("1");
    expect(capture.last?.bodyText).toContain("usage_limit_reached");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

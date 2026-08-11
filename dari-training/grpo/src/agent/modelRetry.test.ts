import { afterEach, describe, expect, it, vi } from "vitest";

import type { SandboxOneTurnResult } from "./types.js";
import {
  classifyModelTurnError,
  classifyThrownModelCallError,
  createSandboxModelCallRetryEvent,
  createSandboxModelCallStatus,
  modelCallRetryDelayMs,
  shortModelCallErrorMessage,
  sleepModelCallRetry,
} from "./modelRetry.js";

function assistantMessage(
  overrides: Record<string, unknown> = {},
): SandboxOneTurnResult["assistantMessage"] {
  return {
    role: "assistant",
    content: [],
    timestamp: 1,
    ...overrides,
  } as unknown as SandboxOneTurnResult["assistantMessage"];
}

function turn(overrides: Partial<SandboxOneTurnResult> = {}): SandboxOneTurnResult {
  return {
    messages: [],
    events: [],
    assistantMessage: assistantMessage(),
    terminal: false,
    toolCallCount: 0,
    toolErrorCount: 0,
    hadModelError: true,
    hadToolError: false,
    trace: {} as SandboxOneTurnResult["trace"],
    ...overrides,
  };
}

describe("model retry classification", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("ignores successful turns and extracts provider errors from assistant fields", () => {
    expect(classifyModelTurnError(turn({ hadModelError: false }))).toBeUndefined();

    const classification = classifyModelTurnError(
      turn({
        stopReason: "HTTP 503",
        assistantMessage: assistantMessage({
          content: [
            { type: "text", text: "service unavailable sk-abcdefghijkl" },
            { type: "thinking", thinking: "ignored" },
          ],
          errorMessage: "api_key=top-secret timeout",
          message: "network failure",
          error: { message: "socket hang up" },
          metadata: {
            errorMessage: "rate limit",
            error: { message: "overloaded" },
          },
        }),
      }),
    );

    expect(classification).toMatchObject({ retryable: true, stopReason: "HTTP 503" });
    expect(classification?.message).toContain("api_key=[redacted]");
    expect(classification?.message).toContain("[redacted]");
    expect(classification?.message).not.toContain("top-secret");
    expect(classification?.message).not.toContain("sk-abcdefghijkl");
  });

  it("does not retry tool failures just because their text contains a timeout", () => {
    expect(
      classifyModelTurnError(
        turn({
          hadToolError: true,
          toolErrorCount: 1,
          assistantMessage: assistantMessage({
            content: [{ type: "text", text: "bash tool command timed out" }],
          }),
        }),
      ),
    ).toEqual({ retryable: false, message: "bash tool command timed out" });
  });

  it("classifies thrown transport, provider, product, and unrelated errors", () => {
    const transport = new Error("fetch failed with Bearer secret-token", {
      cause: new Error("ECONNRESET api-key=hidden"),
    });
    expect(classifyThrownModelCallError(transport)).toEqual({
      retryable: true,
      message: "Error: fetch failed with Bearer [redacted] caused by Error: ECONNRESET api-key=[redacted]",
    });
    expect(classifyThrownModelCallError("OpenAI invalid request 400")).toEqual({
      retryable: false,
      message: "OpenAI invalid request 400",
    });
    expect(classifyThrownModelCallError("command exited with code 1")).toBeUndefined();
    expect(classifyThrownModelCallError({ reason: "ordinary failure" })).toBeUndefined();
  });

  it("builds retry artifacts with and without optional diagnostic fields", () => {
    const minimal = createSandboxModelCallRetryEvent({
      outcome: "non_retryable_model_error",
      attempt: 1,
      maxAttempts: 1,
      retrying: false,
      model: { provider: "openai", model: "gpt-test" },
    });
    expect(minimal).toMatchObject({
      schemaVersion: 1,
      kind: "sandbox_model_call_retry",
      attempt: 1,
    });
    expect(minimal).not.toHaveProperty("message");

    const classification = { retryable: true, message: "timeout", stopReason: "error" };
    const detailed = createSandboxModelCallRetryEvent({
      outcome: "retryable_model_provider_error_retried",
      attempt: 2,
      maxAttempts: 3,
      retrying: true,
      model: { provider: "openai", model: "gpt-test", thinkingLevel: "high" },
      classification,
      delayMs: 50,
      eventsPath: "/tmp/events.jsonl",
      tracePath: "/tmp/trace.json",
      error: new TypeError("provider failed"),
    });
    expect(detailed).toMatchObject({
      delayMs: 50,
      stopReason: "error",
      message: "timeout",
      eventsPath: "/tmp/events.jsonl",
      tracePath: "/tmp/trace.json",
      error: { name: "TypeError", message: "provider failed" },
    });

    expect(
      createSandboxModelCallStatus({
        status: "retryable_model_provider_error_exhausted",
        attempts: 3,
        maxAttempts: 3,
        artifactPath: "/tmp/retries.json",
        classification,
      }),
    ).toEqual({
      status: "retryable_model_provider_error_exhausted",
      attempts: 3,
      maxAttempts: 3,
      artifactPath: "/tmp/retries.json",
      message: "timeout",
    });
    expect(
      createSandboxModelCallStatus({
        status: "non_retryable_model_error",
        attempts: 1,
        maxAttempts: 1,
        artifactPath: "/tmp/retries.json",
      }),
    ).not.toHaveProperty("message");
  });

  it("computes retry delays, sleeps only when needed, and summarizes errors", async () => {
    expect(modelCallRetryDelayMs(3, 25)).toBe(75);
    expect(shortModelCallErrorMessage({ retryable: true, message: "network down" })).toBe("network down");
    expect(shortModelCallErrorMessage({ retryable: true, stopReason: "timeout" })).toBe("timeout");
    expect(shortModelCallErrorMessage(undefined)).toBe("model-provider error");

    await sleepModelCallRetry(0);
    vi.useFakeTimers();
    let completed = false;
    const sleeping = sleepModelCallRetry(10).then(() => {
      completed = true;
    });
    await vi.advanceTimersByTimeAsync(9);
    expect(completed).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await sleeping;
    expect(completed).toBe(true);
  });
});

import { SELECTOR_LEASE_TURNS } from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { contextWindowOverride } from "@mupt-ai/dari-gateway/models/runtime_overrides";
import {
  selectModel,
  type SelectorAdapterArgs,
  type SelectorBackend,
  type SelectorRun,
} from "@mupt-ai/dari-gateway/strategies/routing";
import { withSelectorFallback } from "./selector_fallback";

const CANDIDATES = [
  { model: "openai/gpt-5.4", reasoningEffort: "medium" as const },
  { model: "deepseek-ai/DeepSeek-V4-Pro-0813", reasoningEffort: "high" as const },
];

const REQUEST = {
  model: "dari/routing",
  messages: [{ role: "user" as const, content: "hello" }],
};

function runFromArgs(args: SelectorAdapterArgs, reason: string): SelectorRun {
  return {
    decision: {
      selectedModel: "openai/gpt-5.4",
      reasoningEffort: "medium",
      reason,
    },
    selectorModel: args.selectorModel,
    candidates: args.candidates,
    selectorInput: args.selectorInput,
    selectorRequest: args.selectorRequest,
    outputText: reason,
    usage: null,
    latencyMs: 1,
  };
}

function stubBackend(overrides: Partial<SelectorBackend>): SelectorBackend {
  return {
    selectorModel: "stub",
    contextWindowChars: async () => 1_000_000,
    select: async (args) => runFromArgs(args, "stub decision"),
    ...overrides,
  };
}

function failingPrimary(overrides: Partial<SelectorBackend> = {}): SelectorBackend {
  return stubBackend({
    selectorModel: "grpo-policy",
    select: async () => {
      throw new HttpError(502, "GRPO policy request failed.", "selector_execution_failed");
    },
    ...overrides,
  });
}

test("falls back to the LLM selector when the policy select fails", async () => {
  let fallbackCalls = 0;
  const fallback = stubBackend({
    selectorModel: "openai/gpt-5.6-luna",
    select: async (args) => {
      fallbackCalls += 1;
      return runFromArgs(args, "Cheap request.");
    },
  });

  const run = await selectModel({
    messages: REQUEST.messages,
    candidates: CANDIDATES,
    selectorBackend: withSelectorFallback(failingPrimary(), fallback),
  });

  expect(fallbackCalls).toBe(1);
  expect(run.selectorModel).toBe("openai/gpt-5.6-luna");
  expect(run.decision.selectedModel).toBe("openai/gpt-5.4");
  expect(run.decision.reason).toBe(
    "Policy unavailable; openai/gpt-5.6-luna fallback: Cheap request.",
  );
});

test("does not consult the fallback when the policy succeeds", async () => {
  let fallbackCalls = 0;
  const primary = stubBackend({
    selectorModel: "grpo-policy",
    select: async (args) => runFromArgs(args, "Policy decision."),
  });
  const fallback = stubBackend({
    select: async (args) => {
      fallbackCalls += 1;
      return runFromArgs(args, "unexpected");
    },
  });

  const run = await selectModel({
    messages: REQUEST.messages,
    candidates: CANDIDATES,
    selectorBackend: withSelectorFallback(primary, fallback),
  });

  expect(fallbackCalls).toBe(0);
  expect(run.selectorModel).toBe("grpo-policy");
  expect(run.decision.reason).toBe("Policy decision.");
});

test("propagates fallback failures when both selectors fail", async () => {
  const fallback = stubBackend({
    select: async () => {
      throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
    },
  });

  await expect(
    selectModel({
      messages: REQUEST.messages,
      candidates: CANDIDATES,
      selectorBackend: withSelectorFallback(failingPrimary(), fallback),
    }),
  ).rejects.toThrow("Selector request failed.");
});

test("tries each fallback in order until one decides", async () => {
  const attempted: string[] = [];
  const jev = stubBackend({
    selectorModel: "typesafe/jev-latest",
    select: async () => {
      attempted.push("jev");
      throw new HttpError(502, "Jev request failed.", "selector_execution_failed");
    },
  });
  const luna = stubBackend({
    selectorModel: "openai/gpt-6-luna",
    select: async (args) => {
      attempted.push("luna");
      return runFromArgs(args, "Cheap request.");
    },
  });

  const run = await selectModel({
    messages: REQUEST.messages,
    candidates: CANDIDATES,
    selectorBackend: withSelectorFallback(failingPrimary(), jev, luna),
  });

  expect(attempted).toEqual(["jev", "luna"]);
  expect(run.selectorModel).toBe("openai/gpt-6-luna");
  expect(run.decision.reason).toBe("Policy unavailable; openai/gpt-6-luna fallback: Cheap request.");
});

test("rebuilds the selector request for the fallback backend", async () => {
  const primary = failingPrimary({
    contextWindowChars: async () => 5_000,
    prepareMessages: (messages) =>
      messages.map((message) => ({ ...message, content: "compacted" })),
  });
  let fallbackRequest: SelectorAdapterArgs | null = null;
  const fallback = stubBackend({
    selectorModel: "openai/gpt-5.6-luna",
    select: async (args) => {
      fallbackRequest = args;
      return runFromArgs(args, "ok");
    },
  });

  await selectModel({
    messages: REQUEST.messages,
    candidates: CANDIDATES,
    selectorBackend: withSelectorFallback(primary, fallback),
  });

  // The fallback's request is rebuilt from the original messages, not the
  // primary's compacted preparation.
  expect(JSON.stringify(fallbackRequest!.selectorRequest)).toContain("hello");
  expect(JSON.stringify(fallbackRequest!.selectorRequest)).not.toContain("compacted");
  expect(fallbackRequest!.selectorModel).toBe("openai/gpt-5.6-luna");
});

test("assumes the lease protocol when discovery fails instead of failing", async () => {
  const primary = failingPrimary({
    negotiatedLeaseTurns: async () => {
      throw new Error("connect ECONNREFUSED");
    },
  });
  const composite = withSelectorFallback(primary, stubBackend({}));

  // Reporting the lease menu keeps the runtime on per-turn selection, where
  // the select fallback engages, rather than the stateless hold.
  expect(await composite.negotiatedLeaseTurns!()).toEqual([...SELECTOR_LEASE_TURNS]);
});

test("delegates successful lease discovery to the policy", async () => {
  const primary = failingPrimary({
    negotiatedLeaseTurns: async () => [5],
  });
  const composite = withSelectorFallback(primary, stubBackend({}));

  expect(await composite.negotiatedLeaseTurns!()).toEqual([5]);
});

test("omits lease negotiation when the policy backend has none", () => {
  const composite = withSelectorFallback(stubBackend({}), stubBackend({}));
  expect(composite.negotiatedLeaseTurns).toBeUndefined();
});

// Asserted on the override itself: other test files mock the Pi registry
// module process-wide, so going through modelContextWindow is order-dependent.
test("the last-resort GPT-6 Luna selector has a context window", () => {
  expect(contextWindowOverride("openai/gpt-6-luna")).toBeGreaterThan(0);
});

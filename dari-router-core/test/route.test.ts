import { expect, test } from "bun:test";

import { RouterCoreError } from "../src/errors.js";
import { finalizeRoute, prepareRoute, route, type RouteInput } from "../src/route.js";
import type { CandidateModelMetadata } from "../src/compatibility.js";
import type { ModelPricing } from "../src/cost.js";
import type { SelectorInput } from "../src/selector_input.js";

const MINI = "openai/gpt-4.1-mini";
const SONNET = "anthropic/claude-sonnet-4-6";

const METADATA: Record<string, CandidateModelMetadata> = {
  [MINI]: {
    provider: "openai",
    api: "openai-responses",
    supportsImageInput: true,
    supportsHostedWebSearch: true,
    supportsStructuredOutput: true,
    supportedThinkingLevels: ["medium"],
  },
  [SONNET]: {
    provider: "anthropic",
    api: "anthropic-messages",
    supportsImageInput: true,
    supportsHostedWebSearch: false,
    supportsStructuredOutput: false,
    supportedThinkingLevels: ["medium"],
  },
};

const PRICING: Record<string, ModelPricing> = {
  [MINI]: { input: 0.4, output: 1.6, cacheRead: 0.1, cacheWrite: 0.4 },
  [SONNET]: { input: 3, output: 15, cacheRead: 0.3, cacheWrite: 3.75 },
};

function routeInput(overrides: Partial<RouteInput> = {}): RouteInput {
  return {
    candidateModels: [MINI, SONNET],
    metadataLookup: (modelId) => {
      const metadata = METADATA[modelId];
      if (!metadata) throw new Error(`unexpected model ${modelId}`);
      return metadata;
    },
    requiredCapabilities: [],
    strategy: "slm",
    pricing: (model) => PRICING[model] ?? null,
    messages: [
      { role: "system", content: "You are a helpful assistant." },
      { role: "user", content: "Summarize the release notes." },
      { role: "assistant", content: "Which release?" },
      { role: "user", content: "The latest one." },
    ],
    chainsByModel: new Map([
      [MINI, ["mini-h1", "mini-h2"]],
      [SONNET, ["sonnet-h1", "sonnet-h2"]],
    ]),
    prefixHits: [
      {
        hash: "mini-h1",
        conversation_id: "conv_1",
        model: MINI,
        next_model: MINI,
        next_reasoning_effort: "medium",
        message_depth: 1,
        block_depth: 1,
        prompt_tokens: 2048,
        input_tokens: 2048,
        cache_read_tokens: 0,
        cache_write_tokens: 2048,
        tool_choice_fp: "fp-tools",
        response_format_fp: "fp-format",
        reasoning_bucket: "medium",
        reason: "warm incumbent",
        updated_at: "2026-07-21T00:00:00Z",
      },
    ],
    toolChoiceFp: "fp-tools",
    responseFormatFp: "fp-format",
    evals: [
      {
        id: "evl_1",
        name: "SWE-bench Verified",
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: MINI, score: 67, notes: "fast" },
          { model_id: SONNET, score: 81, notes: null, thinking_level: "medium" },
        ],
      },
    ],
    selectorModel: "selector/model",
    selectorContextWindowChars: 200_000,
    ...overrides,
  };
}

test("prepareRoute recovers conversation state and builds the selector request", () => {
  const prepared = prepareRoute(routeInput());

  expect(prepared.warnings).toEqual([]);
  expect(prepared.conversationId).toBe("conv_1");
  expect(prepared.previousDecision).toEqual({
    model: MINI,
    reasoningEffort: "medium",
    reason: "warm incumbent",
  });
  expect(prepared.candidateResolution.candidates).toEqual([
    { model: MINI, reasoningEffort: "medium" },
    { model: SONNET, reasoningEffort: "medium" },
  ]);

  const estimateByModel = new Map(
    prepared.costEstimates.map((estimate) => [estimate.model, estimate]),
  );
  // The incumbent re-reads its warm prefix; the cold switch pays full price.
  expect(estimateByModel.get(MINI)?.warm_tokens).toBe(2048);
  expect(estimateByModel.get(SONNET)?.warm_tokens).toBe(0);

  const selectorPreparation = prepared.selectorPreparation;
  if (!selectorPreparation) throw new Error("expected a selector preparation");
  const input = selectorPreparation.selectorInput as SelectorInput;
  expect(input.candidate_pairs).toEqual([
    { model: MINI, thinking_level: "medium" },
    { model: SONNET, thinking_level: "medium" },
  ]);
  expect(input.previous_decision).toEqual({
    model: MINI,
    thinking_level: "medium",
    reason: "warm incumbent",
  });
  expect(input.imported_evals).toHaveLength(1);
  expect(selectorPreparation.selectorRequest.model).toBe("selector/model");
  expect(selectorPreparation.selectorRequest.reasoning_effort).toBe("off");
});

test("cross-model anchors size the tail from the candidate's chain", () => {
  const prepared = prepareRoute(routeInput({
    tailCharsByHashByModel: new Map([
      [MINI, new Map([["mini-h1", 4]])],
      [SONNET, new Map([["sonnet-h1", 400]])],
    ]),
  }));
  const estimateByModel = new Map(
    prepared.costEstimates.map((estimate) => [estimate.model, estimate]),
  );

  expect(estimateByModel.get(MINI)?.est_prompt_tokens).toBe(2049);
  expect(estimateByModel.get(SONNET)?.est_prompt_tokens).toBe(2353);
});

test("zdr blanks previous-decision reasons recovered from prefix state", () => {
  const prepared = prepareRoute(routeInput({ zdr: true }));
  expect(prepared.previousDecision).toEqual({
    model: MINI,
    reasoningEffort: "medium",
    reason: "",
  });
});

test("finalizeRoute validates the selector output against the candidates", () => {
  const prepared = prepareRoute(routeInput());
  const result = finalizeRoute(
    prepared,
    JSON.stringify({
      selected_model: MINI,
      reasoning_effort: "medium",
      reason: "warm and cheap",
      fallback_model: SONNET,
      fallback_reasoning_effort: "medium",
      fallback_reason: "cross-provider fallback",
    }),
  );
  expect(result.decision.selectedModel).toBe(MINI);
  expect(result.fallbackDecision?.selectedModel).toBe(SONNET);

  expect(() =>
    finalizeRoute(
      prepared,
      JSON.stringify({ selected_model: "openai/o3", reasoning_effort: "medium", reason: "x" }),
    ),
  ).toThrow("outside this router's candidates");
});

test("route runs the injected selector against the prepared request", async () => {
  const seen: unknown[] = [];
  const result = await route(routeInput(), {
    select: async (request) => {
      seen.push(request);
      return JSON.stringify({
        selected_model: MINI,
        reasoning_effort: "medium",
        reason: "warm incumbent continues",
        fallback_model: SONNET,
        fallback_reasoning_effort: "medium",
        fallback_reason: "different provider",
      });
    },
  });

  expect(seen).toHaveLength(1);
  expect(result.decision).toEqual({
    selectedModel: MINI,
    reasoningEffort: "medium",
    reason: "warm incumbent continues",
  });
  expect(result.prepared.candidateResolution.pruning).not.toBeNull();
});

test("structured output requirements narrow candidates before selection", () => {
  const prepared = prepareRoute(routeInput({ requiredCapabilities: ["structured_output"] }));
  expect(prepared.candidateResolution.candidates).toEqual([
    { model: MINI, reasoningEffort: "medium" },
  ]);
});

test("a custom strategy without configuration yields no selector preparation", async () => {
  const input = routeInput({ strategy: "custom", customConfig: null });
  const prepared = prepareRoute(input);
  expect(prepared.selectorPreparation).toBeNull();

  await expect(
    route(input, { select: async () => "" }),
  ).rejects.toThrow(RouterCoreError);
});

test("cost estimation failures degrade to warnings instead of failing the route", () => {
  const prepared = prepareRoute(
    routeInput({
      pricing: () => {
        throw new Error("pricing backend exploded");
      },
    }),
  );
  expect(prepared.warnings).toHaveLength(1);
  expect(prepared.warnings[0]?.phase).toBe("cost_estimation");
  expect(prepared.costEstimates).toEqual([]);
  expect(prepared.candidateResolution.candidates).toHaveLength(2);
});

// A hit past the cache-warmth window still names the conversation: identity
// hits recover the id and previous decision, but never feed cost estimation.
test("stale identity hits recover the conversation without claiming warmth", () => {
  const staleHit = routeInput().prefixHits![0]!;
  const prepared = prepareRoute(
    routeInput({
      prefixHits: [],
      identityPrefixHits: [staleHit],
    }),
  );

  expect(prepared.conversationId).toBe("conv_1");
  expect(prepared.identityMatchDepth).toBe(1);
  expect(prepared.previousDecision).toEqual({
    model: MINI,
    reasoningEffort: "medium",
    reason: "warm incumbent",
  });
  for (const estimate of prepared.costEstimates) {
    expect(estimate.warm_tokens).toBe(0);
  }
});

// An echo-mutating client misses every strict chain but still matches the
// loose tier; identity survives while the cache is correctly treated cold.
test("loose-tier matches recover the conversation when strict chains miss", () => {
  const looseHit = {
    ...routeInput().prefixHits![0]!,
    hash: "hash-not-in-any-chain",
    loose_hash: "loose-h2",
    conversation_id: "conv_loose",
  };
  const prepared = prepareRoute(
    routeInput({
      prefixHits: [],
      identityPrefixHits: [looseHit],
      looseChain: ["loose-h1", "loose-h2"],
    }),
  );

  expect(prepared.conversationId).toBe("conv_loose");
  expect(prepared.identityMatchDepth).toBe(2);
  for (const estimate of prepared.costEstimates) {
    expect(estimate.warm_tokens).toBe(0);
  }
});

// When both tiers match different entries, the deepest position wins —
// depth measures how much of the conversation the entry accounts for.
test("the deepest identity hit wins across hash tiers", () => {
  const shallowStrict = routeInput().prefixHits![0]!; // depth 1 on MINI chain
  const deepLoose = {
    ...shallowStrict,
    hash: "hash-not-in-any-chain",
    loose_hash: "loose-h3",
    conversation_id: "conv_deep",
    reason: "deeper continuation",
  };
  const prepared = prepareRoute(
    routeInput({
      identityPrefixHits: [shallowStrict, deepLoose],
      looseChain: ["loose-h1", "loose-h2", "loose-h3"],
    }),
  );

  expect(prepared.conversationId).toBe("conv_deep");
  expect(prepared.identityMatchDepth).toBe(3);
});

// Loose hashes are non-unique: transcript twins can collide at equal depth.
// The pick must be deterministic and principled — a strict (byte-identical)
// match beats a loose-only one, and among loose-only twins the most recently
// active entry wins, regardless of result-set order.
test("equal-depth identity ties prefer strict matches, then recency", () => {
  const base = routeInput().prefixHits![0]!;
  const strictHit = {
    ...base,
    conversation_id: "conv_strict",
    updated_at: "2026-07-21T00:00:00Z",
  }; // matches MINI chain at depth 1
  const looseTwin = {
    ...base,
    hash: "hash-not-in-any-chain",
    loose_hash: "loose-h1",
    conversation_id: "conv_loose_twin",
    updated_at: "2026-07-21T00:05:00Z",
  }; // loose depth 1, newer — but strict must still win
  for (const order of [[strictHit, looseTwin], [looseTwin, strictHit]]) {
    const prepared = prepareRoute(
      routeInput({
        prefixHits: [],
        identityPrefixHits: order,
        looseChain: ["loose-h1"],
      }),
    );
    expect(prepared.conversationId).toBe("conv_strict");
  }

  const olderTwin = {
    ...looseTwin,
    conversation_id: "conv_older_twin",
    updated_at: "2026-07-21T00:01:00Z",
  };
  for (const order of [[looseTwin, olderTwin], [olderTwin, looseTwin]]) {
    const prepared = prepareRoute(
      routeInput({
        prefixHits: [],
        identityPrefixHits: order,
        looseChain: ["loose-h1"],
      }),
    );
    expect(prepared.conversationId).toBe("conv_loose_twin");
  }
});

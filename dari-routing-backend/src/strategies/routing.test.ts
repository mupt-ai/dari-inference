import type { ChatCompletionRequest } from "@dari/router-core";
import { afterAll, beforeEach, expect, mock, test } from "bun:test";

import { interactionToChatCompletions } from "../protocol/output/chat_completions_request";
import type { InteractionRequest } from "../interaction/types";

let selectorMessage: Record<string, unknown>;
let selectorMessageQueue: Array<Record<string, unknown>>;
let selectorRequests: Array<Record<string, unknown>>;
let selectorEfforts: Array<string | undefined>;
let selectorError: Error | null;
let selectorContextWindows: Record<string, number | null>;

function mediumCandidates(...models: string[]) {
  return models.map((model) => ({ model, reasoningEffort: "medium" as const }));
}

mock.module("../providers/pi", () => ({
  completeInteractionModel: async (args: {
    request: InteractionRequest;
    selectedReasoningEffort?: string;
  }) => {
    selectorRequests.push(interactionToChatCompletions(args.request));
    selectorEfforts.push(args.selectedReasoningEffort);
    if (selectorError) throw selectorError;
    return {
      message: selectorMessageQueue.shift() ?? selectorMessage,
      source: { provider: "openai", api: "openai-responses", model: "gpt-5.4-nano" },
    };
  },
  streamInteractionModel: async () => {
    throw new Error("streamInteractionModel should not be called in routing tests");
  },
  modelContextWindow: async (modelId: string) => selectorContextWindows[modelId] ?? null,
  modelMetadataLookup: async () => (modelId: string) => ({
    model: { id: modelId, reasoning: false },
    supportedThinkingLevels: ["off", "minimal", "low", "medium", "high", "xhigh"],
  }),
}));

const {
  createLlmSelectorBackend,
  selectModel: selectModelWithBackend,
  selectorTraceFromError,
  validateRoutingRequest,
} = await import("./routing");
mock.restore();

type SelectModelArgs = Omit<
  Parameters<typeof selectModelWithBackend>[0],
  "selectorBackend"
>;
let selectorBackend = createLlmSelectorBackend({
  model: "openai/gpt-5.6-luna",
  apiKey: "sk-selector",
});

function selectModel(args: SelectModelArgs) {
  return selectModelWithBackend({ ...args, selectorBackend });
}

beforeEach(() => {
  selectorBackend = createLlmSelectorBackend({
    model: "openai/gpt-5.6-luna",
    apiKey: "sk-selector",
  });
  selectorRequests = [];
  selectorEfforts = [];
  selectorMessageQueue = [];
  selectorError = null;
  selectorContextWindows = {
    "openai/gpt-5.6-luna": 128_000,
    "fireworks/deepseek-ai/DeepSeek-V4-Pro": 131_000,
  };
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reasoning_effort: "medium", reason: "fast" }) }],
  };
});

afterAll(() => {
  mock.restore();
});

test("validates requests against saved router models", () => {
  expect(
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      ["openai/gpt-4.1-mini", "openai/gpt-4.1-mini"],
    ),
  ).toEqual(["openai/gpt-4.1-mini"]);

  expect(() =>
    validateRoutingRequest(
      { model: "openai/gpt-4.1-mini", messages: [{ role: "user", content: "hello" }] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Only model 'dari/routing' is supported.");
  expect(() => validateRoutingRequest({ model: "dari/routing", messages: [] }, ["openai/gpt-4.1-mini"])).toThrow(
    "messages must include at least one message.",
  );
});

test("rejects unsupported message roles and remote image URLs", () => {
  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "moderator", content: "hello" }] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Unsupported message role");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [
          { role: "user", content: [{ type: "image_url", image_url: { url: "https://example.com/image.png" } }] },
        ],
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Unsupported image_url");
});

test("rejects malformed message content, options, tool history, and tool definitions", () => {
  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: [null] } as any] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Unsupported content part");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: { type: "text", text: "hello" } } as any] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("content must be a string, an array, or null");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: "hello" }], stream: "false" as any },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("stream must be a boolean");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "user", content: "hello" }], n: 2 } as ChatCompletionRequest,
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("Only n=1 is supported");

  expect(() =>
    validateRoutingRequest(
      { model: "dari/routing", messages: [{ role: "tool", content: "72 and sunny" }] },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("tool_call_id is required");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        tools: [{ type: "function", function: { parameters: { type: "object" } } }],
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("function.name must be a non-empty string");
});

test("validates reasoning request options", () => {
  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning_effort: "turbo" as never,
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("reasoning_effort is not supported.");

  expect(() =>
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning: { effort: "high" },
      } as ChatCompletionRequest,
      ["openai/gpt-4.1-mini"],
    ),
  ).toThrow("reasoning is not supported; use reasoning_effort.");

  expect(
    validateRoutingRequest(
      {
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
        reasoning_effort: "off",
      },
      ["openai/gpt-4.1-mini"],
    ),
  ).toEqual(["openai/gpt-4.1-mini"]);
});

test("selects a model returned as strict JSON", async () => {
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
  });

  expect(run.decision).toEqual({
    selectedModel: "openai/gpt-4.1-mini",
    reasoningEffort: "medium",
    reason: "fast",
  });
  expect(run.selectorModel).toBe("openai/gpt-5.6-luna");
  expect(run.outputText).toContain("openai/gpt-4.1-mini");
  expect(selectorEfforts).toEqual([undefined]);
});

test("passes a configured reasoning effort to the selector completion", async () => {
  selectorBackend = createLlmSelectorBackend({
    model: "openai/gpt-5.6-luna",
    apiKey: "sk-selector",
    reasoningEffort: "low",
  });

  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
  });

  expect(selectorEfforts).toEqual(["low"]);
});

test("keeps custom routing on the LLM selector", async () => {
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"),
    customRules: [
      {
        when: "For greetings",
        use: "openai/gpt-4.1-mini",
        thinking_level: "medium",
      },
    ],
  });

  expect(run.selectorModel).toBe("openai/gpt-5.6-luna");
  expect(selectorRequests).toHaveLength(1);
});

test("derives the first eligible fallback in the runtime when any provider is allowed", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-4.1-mini",
          reasoning_effort: "medium",
          reason: "best",
        }),
      },
    ],
  };

  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "openai/gpt-5.5",
      "anthropic/claude-sonnet-4-6",
    ),
    modelFallbackEnabled: true,
    fallbackRequiresDifferentProvider: false,
  });

  expect(run.fallbackDecision).toEqual({
    selectedModel: "openai/gpt-5.5",
    reasoningEffort: "medium",
    reason: "Runtime-selected fallback for the routed primary decision.",
  });
  expect(run.selectorInput).not.toHaveProperty("fallback_config");
  const responseSchema = (
    selectorRequests[0].response_format as Record<string, Record<string, Record<string, unknown>>>
  ).json_schema.schema;
  expect(responseSchema.properties).not.toHaveProperty("fallback_model");
  const systemPrompt = (
    selectorRequests[0].messages as Array<{ role: string; content: string }>
  )[0]?.content;
  expect(systemPrompt).not.toContain("second-best fallback");
});

test("runtime fallback skips same-provider candidates when a different provider is required", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-4.1-mini",
          reasoning_effort: "medium",
          reason: "best",
        }),
      },
    ],
  };

  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "openai/gpt-5.5",
      "anthropic/claude-sonnet-4-6",
    ),
    modelFallbackEnabled: true,
    fallbackRequiresDifferentProvider: true,
  });

  expect(run.fallbackDecision).toEqual({
    selectedModel: "anthropic/claude-sonnet-4-6",
    reasoningEffort: "medium",
    reason: "Runtime-selected fallback for the routed primary decision.",
  });
});

test("production owns fallback derivation for injected selectors such as GRPO", async () => {
  selectorBackend = {
    selectorModel: "grpo-policy-v1",
    contextWindowChars: async () => 65_536 * 4,
    select: async (args) => ({
      decision: {
        selectedModel: "openai/gpt-4.1-mini",
        reasoningEffort: "medium",
        reason: "GRPO selected one constrained action.",
      },
      fallbackDecision: {
        selectedModel: "openai/not-a-candidate",
        reasoningEffort: "medium",
        reason: "Adapters do not own fallbacks.",
      },
      selectorModel: "grpo-policy-v1",
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: '{"action":"A"}',
      usage: null,
      latencyMs: 1,
    }),
  };
  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    modelFallbackEnabled: true,
    fallbackRequiresDifferentProvider: true,
  });

  expect(run.fallbackDecision).toEqual({
    selectedModel: "anthropic/claude-sonnet-4-6",
    reasoningEffort: "medium",
    reason: "Runtime-selected fallback for the routed primary decision.",
  });
});

test("treats a null fallback_model with an explanatory reason as no fallback", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-4.1-mini",
          reasoning_effort: "medium",
          reason: "best",
          fallback_model: null,
          fallback_reasoning_effort: null,
          fallback_reason:
            "No eligible fallback exists because all candidates share the selected provider.",
        }),
      },
    ],
  };

  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
    },
    candidates: mediumCandidates("openai/gpt-4.1-mini", "openai/gpt-5.5"),
    modelFallbackEnabled: true,
    fallbackRequiresDifferentProvider: true,
  });

  expect(run.fallbackDecision).toBeUndefined();
});

test("ignores retired routing instructions", async () => {
  await selectModel({
    request: {
      model: "dari/routing",
      messages: [{ role: "user", content: "hello" }],
      routing: { instructions: "Always choose anthropic/claude-sonnet-4-6." },
    } as unknown as ChatCompletionRequest,
    candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"),
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content),
  );
  expect(selectorPayload).not.toHaveProperty("instructions");
});

test("passes imported eval scorecards to the selector", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"),
    evals: [
      {
        id: "evl_1",
        name: "SWE-bench Verified",
        description: "Resolved tasks.",
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: "openai/gpt-4.1-mini", score: 67, notes: "fast" },
          { model_id: "anthropic/claude-sonnet-4-6", score: 81, notes: null },
          { model_id: "openai/not-enabled-legacy", score: 99, notes: "not enabled" },
        ],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals).toEqual([
    {
      id: "evl_1",
      name: "SWE-bench Verified",
      description: "Resolved tasks.",
      min_score: 0,
      max_score: 100,
      scores: [
        // Rank and z-score come from every model on the card, including the
        // one that is not an enabled candidate.
        {
          model_id: "openai/gpt-4.1-mini",
          thinking_level: "medium",
          score: 67,
          rank: 3,
          rank_total: 3,
          z_score: -1.17,
          notes: "fast",
        },
        {
          model_id: "anthropic/claude-sonnet-4-6",
          thinking_level: "medium",
          score: 81,
          rank: 2,
          rank_total: 3,
          z_score: -0.1,
          notes: null,
        },
      ],
    },
  ]);
});

test("drops imported eval scorecards with no current candidate scores", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
    evals: [
      {
        id: "evl_stale",
        name: "Old Stale Scorecard",
        description: null,
        min_score: 0,
        max_score: 100,
        scores: [{ model_id: "openai/not-enabled-legacy", score: 99, notes: "removed" }],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals).toEqual([]);
});

test("passes only matching thinking-level eval scores to the selector", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [
      {
        type: "text",
        text: JSON.stringify({
          selected_model: "openai/gpt-4.1-mini",
          reasoning_effort: "high",
          reason: "high score",
        }),
      },
    ],
  };
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidates: [
      { model: "openai/gpt-4.1-mini", reasoningEffort: "high" },
      { model: "anthropic/claude-sonnet-4-6", reasoningEffort: "off" },
    ],
    evals: [
      {
        id: "evl_reasoning",
        name: "Reasoning Bench",
        description: null,
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: "openai/gpt-4.1-mini", score: 11, notes: "low row", thinking_level: "low" },
          { model_id: "openai/gpt-4.1-mini", score: 67, notes: "high row", thinking_level: "high" },
          { model_id: "anthropic/claude-sonnet-4-6", score: 81, notes: "generic" },
          { model_id: "anthropic/claude-sonnet-4-6", score: 22, notes: "off row", thinking_level: "off" },
        ],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals).toEqual([
    {
      id: "evl_reasoning",
      name: "Reasoning Bench",
      description: null,
      min_score: 0,
      max_score: 100,
      scores: [
        {
          model_id: "openai/gpt-4.1-mini",
          score: 67,
          rank: 2,
          rank_total: 4,
          z_score: 0.74,
          notes: "high row",
          thinking_level: "high",
        },
        {
          model_id: "anthropic/claude-sonnet-4-6",
          score: 22,
          rank: 3,
          rank_total: 4,
          z_score: -0.79,
          notes: "off row",
          thinking_level: "off",
        },
      ],
    },
  ]);
});

test("passes public eval scorecards to the selector", async () => {
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "debug this flaky test" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-5"),
    evals: [
      {
        id: "evl_public_hil",
        name: "HiL-Bench",
        description: "Public benchmark scores.",
        min_score: 0,
        max_score: 100,
        scores: [{ model_id: "anthropic/claude-sonnet-4-5", score: 43.6, notes: "Scale row" }],
      },
    ],
  });

  const selectorPayload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(selectorPayload.imported_evals[0]).toMatchObject({
    id: "evl_public_hil",
    scores: [{ model_id: "anthropic/claude-sonnet-4-5", score: 43.6, notes: "Scale row" }],
  });
});

test("filters eval scores to the candidate set and drops emptied cards", async () => {
  // Pruned (or otherwise filtered) models must not leak back into the
  // selector prompt as scorecard evidence.
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
    evals: [
      {
        id: "evl_mixed",
        name: "Mixed",
        description: null,
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: "openai/gpt-4.1-mini", score: 67, notes: null },
          { model_id: "anthropic/claude-sonnet-4-6", score: 81, notes: null },
        ],
      },
      {
        id: "evl_noncandidates_only",
        name: "Non-Candidates Only",
        description: null,
        min_score: 0,
        max_score: 100,
        scores: [{ model_id: "anthropic/claude-sonnet-4-6", score: 90, notes: null }],
      },
    ],
  });

  const payload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(payload.imported_evals).toEqual([
    {
      id: "evl_mixed",
      name: "Mixed",
      description: null,
      min_score: 0,
      max_score: 100,
      scores: [
        {
          model_id: "openai/gpt-4.1-mini",
          thinking_level: "medium",
          score: 67,
          rank: 2,
          rank_total: 2,
          z_score: -1,
          notes: null,
        },
      ],
    },
  ]);
});

test("imputeEvalScores fills missing per-level scores by interpolation", async () => {
  // Candidate runs at "medium" but the card only has "low" and "high" rows.
  // With imputeEvalScores on, medium is linear-interpolated and flagged.
  await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
    imputeEvalScores: true,
    evals: [
      {
        id: "evl_gap",
        name: "Gap",
        description: null,
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: "openai/gpt-4.1-mini", score: 60, thinking_level: "low", notes: null },
          { model_id: "openai/gpt-4.1-mini", score: 80, thinking_level: "high", notes: null },
        ],
      },
    ],
  });

  const payload = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content)
  );
  expect(payload.imported_evals).toHaveLength(1);
  expect(payload.imported_evals[0].scores).toEqual([
    expect.objectContaining({
      model_id: "openai/gpt-4.1-mini",
      thinking_level: "medium",
      imputed: true,
    }),
  ]);
});

test("retries malformed selector output once and retains its raw output and cost", async () => {
  selectorMessageQueue = [
    {
      stopReason: "stop",
      usage: {
        input: 10,
        output: 1,
        totalTokens: 11,
        cost: { input: 0.001, output: 0.002, total: 0.003 },
      },
      content: [{ type: "text", text: "not json" }],
    },
    {
      stopReason: "stop",
      usage: {
        input: 4,
        output: 2,
        totalTokens: 6,
        cost: { input: 0.0004, output: 0.0002, total: 0.0006 },
      },
      content: [
        {
          type: "text",
          text: JSON.stringify({
            selected_model: "openai/gpt-4.1-mini",
            reasoning_effort: "medium",
            reason: "valid retry",
          }),
        },
      ],
    },
  ];

  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
  });

  expect(selectorRequests).toHaveLength(2);
  expect(run.rejectedOutputTexts).toEqual(["not json"]);
  expect(run.outputText).toContain("valid retry");
  expect(run.usage).toMatchObject({
    input: 14,
    output: 3,
    totalTokens: 17,
    cost: { input: 0.0014, output: 0.0022, total: 0.0036 },
  });
});

test("rejects invalid selector JSON after one retry and exposes both raw attempts", async () => {
  selectorMessage = { stopReason: "stop", content: [{ type: "text", text: "openai/gpt-4.1-mini" }] };

  let thrown: unknown;
  try {
    await selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidates: mediumCandidates("openai/gpt-4.1-mini"),
    });
  } catch (error) {
    thrown = error;
  }

  expect(thrown).toBeInstanceOf(Error);
  expect((thrown as Error).message).toBe("Selector returned invalid JSON.");
  expect(selectorRequests).toHaveLength(2);
  expect(selectorTraceFromError(thrown)).toMatchObject({
    outputText: "openai/gpt-4.1-mini",
    rejectedOutputTexts: ["openai/gpt-4.1-mini"],
  });
});

test("synthesizes a safe reason when selector omits one", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reasoning_effort: "medium" }) }],
  };
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
  });

  expect(run.decision).toEqual({
    selectedModel: "openai/gpt-4.1-mini",
    reasoningEffort: "medium",
    reason:
      "Selector selected openai/gpt-4.1-mini/medium; no reason was provided.",
  });
});

test("rejects thrown selector responses", async () => {
  selectorError = new Error("sk-selector leaked");
  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidates: mediumCandidates("openai/gpt-4.1-mini"),
    }),
  ).rejects.toThrow("Selector request failed.");
});

test("rejects selector models outside the router", async () => {
  selectorMessage = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/o3", reasoning_effort: "medium", reason: "hard" }) }],
  };

  let thrown: unknown;
  try {
    await selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidates: mediumCandidates("openai/gpt-4.1-mini"),
    });
  } catch (error) {
    thrown = error;
  }

  expect(thrown).toBeInstanceOf(Error);
  expect((thrown as Error).message).toBe(
    "Selector returned a model/thinking-level pair outside this router's candidates.",
  );
  expect(selectorRequests).toHaveLength(1);
  expect(selectorTraceFromError(thrown)?.outputText).toBe(
    JSON.stringify({
      selected_model: "openai/o3",
      reasoning_effort: "medium",
      reason: "hard",
    }),
  );
});

test("selector payload carries previous decision, cost estimates, and the cost directive", async () => {
  const run = await selectModel({
    request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
    previousDecision: { model: "openai/gpt-4.1-mini", reasoningEffort: "medium", reason: "prior turn" },
    costEstimates: [
      {
        model: "openai/gpt-4.1-mini",
        reasoning_effort: "medium",
        warm_tokens: 2000,
        est_prompt_tokens: 2500,
        est_input_cost_usd: 0.0012,
        output_cost_per_mtok: 14,
        pricing_known: true,
        fixed_turn_cost_estimate: {
          output_tokens_per_turn: 2500,
          assumed_reasoning_effort: "medium",
          projections: [
            { projected_turns: 1, total_cost_usd: 0.002 },
            { projected_turns: 10, total_cost_usd: 0.014 },
            { projected_turns: 100, total_cost_usd: 0.31 },
          ],
        },
      },
    ],
  });

  // The selector must stay pinned to a true off; it should not rely on a hard
  // max-token cap to avoid reasoning-token burn. Temperature is omitted because
  // the default selector model does not accept that parameter.
  expect(selectorRequests[0].reasoning_effort).toBe("off");
  expect(selectorRequests[0]).not.toHaveProperty("max_tokens");
  expect(selectorRequests[0].temperature).toBeUndefined();
  const systemText = String((selectorRequests[0].messages as Array<Record<string, unknown>>)[0].content);
  expect(systemText).toContain("capability is never traded away for cost");
  expect(systemText).toContain(
    "A missing benchmark score means that candidate pair was not evaluated",
  );
  expect(systemText).toContain("Prefer the previous_decision pair");
  expect(systemText).toContain("fixed_turn_cost_estimate.projections");
  expect(systemText).toContain("preferred cost-comparison pool");
  expect(systemText).toContain("Do not discard those estimates just because some candidates lack them");
  expect(systemText).toContain("fallback cost evidence");

  const payload = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(payload.previous_decision).toEqual({
    model: "openai/gpt-4.1-mini",
    thinking_level: "medium",
    reason: "prior turn",
  });
  expect(payload.cost_estimates[0]).toMatchObject({
    warm_tokens: 2000,
    output_cost_per_mtok: 14,
    fixed_turn_cost_estimate: {
      projections: [
        { projected_turns: 1, total_cost_usd: 0.002 },
        { projected_turns: 10, total_cost_usd: 0.014 },
        { projected_turns: 100, total_cost_usd: 0.31 },
      ],
    },
  });
  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("selector sees image placeholders, never base64 bytes", async () => {
  const dataUrl = `data:image/png;base64,${"A".repeat(5000)}`;
  await selectModel({
    request: {
      model: "dari/routing",
      messages: [
        {
          role: "user",
          content: [
            { type: "text", text: "what is in this image?" },
            { type: "image_url", image_url: { url: dataUrl } },
          ],
        },
      ],
    },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
  });

  const serialized = String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content);
  expect(serialized).toContain("<image omitted>");
  expect(serialized).not.toContain("A".repeat(100));
  expect(serialized).toContain("what is in this image?");
});

test("oversized selector input trims oldest messages before the selector call", async () => {
  selectorContextWindows["openai/gpt-5.6-luna"] = 1_000;
  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [
        { role: "user", content: "x".repeat(6000) },
        { role: "assistant", content: "old reply" },
        { role: "user", content: "the question that matters" },
      ],
    },
    candidates: mediumCandidates("openai/gpt-4.1-mini"),
  });

  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(selectorRequests).toHaveLength(1);
  const sent = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  const texts = sent.messages.map((message: Record<string, unknown>) => String(message.content));
  expect(texts[0]).toBe("<earlier messages truncated for routing>");
  expect(texts.some((text: string) => text.includes("the question that matters"))).toBe(true);
  expect(texts.some((text: string) => text.includes("x".repeat(4000)))).toBe(false);
});

test("selector sizing accounts for many model and thinking-level pairs", async () => {
  selectorContextWindows["openai/gpt-5.6-luna"] = 4_000;
  const levels = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
  const candidates = Array.from({ length: 12 }, (_, index) =>
    index === 0 ? "openai/gpt-4.1-mini" : `provider/model-${index}`,
  ).flatMap((model) =>
    levels.map((reasoningEffort) => ({ model, reasoningEffort })),
  );

  const run = await selectModel({
    request: {
      model: "dari/routing",
      messages: [
        { role: "user", content: "x".repeat(30_000) },
        { role: "user", content: "route this final request" },
      ],
    },
    candidates,
  });

  expect(run.decision).toMatchObject({
    selectedModel: "openai/gpt-4.1-mini",
    reasoningEffort: "medium",
  });
  expect(selectorRequests).toHaveLength(1);
  const sent = JSON.parse(
    String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content),
  );
  expect(sent.candidate_pairs).toHaveLength(candidates.length);
  expect(sent.messages[0].content).toBe("<earlier messages truncated for routing>");
  expect(sent.messages.at(-1).content).toBe("route this final request");
});

test("single-message selector trim still shrinks when the prompt is barely over budget", async () => {
  const request = {
    model: "dari/routing",
    messages: [{ role: "user", content: "x".repeat(6000) }],
  };
  await selectModel({ request, candidates: mediumCandidates("openai/gpt-4.1-mini") });
  const initialInputChars = JSON.stringify(selectorRequests[0].messages ?? []).length;

  selectorRequests = [];
  selectorContextWindows["openai/gpt-5.6-luna"] = Math.floor((initialInputChars - 128) / 4);
  const run = await selectModel({ request, candidates: mediumCandidates("openai/gpt-4.1-mini") });

  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(selectorRequests).toHaveLength(1);
  const sent = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(sent.messages).toHaveLength(1);
  expect(String(sent.messages[0].content).startsWith("<earlier messages truncated for routing>")).toBe(true);
  expect(String(sent.messages[0].content)).not.toContain("x".repeat(6000));
});

test("single-message multimodal selector trim preserves task text", async () => {
  const request = {
    model: "dari/routing",
    messages: [
      {
        role: "user",
        content: [
          { type: "text", text: `please classify this contract risk ${"x".repeat(6000)}` },
          { type: "image_url", image_url: { url: "data:image/png;base64,abc" } },
        ],
      },
    ],
  };
  await selectModel({ request, candidates: mediumCandidates("openai/gpt-4.1-mini") });
  const initialInputChars = JSON.stringify(selectorRequests[0].messages ?? []).length;

  selectorRequests = [];
  selectorContextWindows["openai/gpt-5.6-luna"] = Math.floor((initialInputChars - 1) / 4);
  const run = await selectModel({ request, candidates: mediumCandidates("openai/gpt-4.1-mini") });

  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(selectorRequests).toHaveLength(1);
  const sent = JSON.parse(String((selectorRequests[0].messages as Array<Record<string, unknown>>)[1].content));
  expect(sent.messages).toHaveLength(1);
  const content = String(sent.messages[0].content);
  expect(content.startsWith("<earlier messages truncated for routing>")).toBe(true);
  expect(content).toContain("please classify this contract risk");
  expect(content).toContain("<image omitted>");
});

test("selector sizing requires selector context window metadata", async () => {
  selectorContextWindows["openai/gpt-5.6-luna"] = null;

  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "x".repeat(4000) }] },
      candidates: mediumCandidates("openai/gpt-4.1-mini"),
    }),
  ).rejects.toThrow("No context window is configured for selector model openai/gpt-5.6-luna.");
  expect(selectorRequests).toHaveLength(0);
});

test("non-context selector errors do not retry", async () => {
  selectorMessage = { stopReason: "error", errorMessage: "rate limited" };
  await expect(
    selectModel({
      request: { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
      candidates: mediumCandidates("openai/gpt-4.1-mini"),
    }),
  ).rejects.toThrow("Selector request failed.");
  expect(selectorRequests).toHaveLength(1);
});

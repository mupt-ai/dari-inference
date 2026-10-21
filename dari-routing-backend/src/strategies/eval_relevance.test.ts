import {
  resolveStrategyCandidates,
  type RouterEval,
  type RoutingCandidate,
} from "@mupt-ai/dari-router/policy-engine";
import { afterEach, expect, test } from "bun:test";

import type { ResolvedRouter } from "@mupt-ai/dari-gateway/types";
import { routeDecision } from "@mupt-ai/dari-gateway/strategies/route_decision";
import type { SelectorAdapterArgs, SelectorBackend, SelectorRun } from "@mupt-ai/dari-gateway/strategies/routing";
import { selectorBackendFromEnvironment } from "./selector_backends";

const CANDIDATES: RoutingCandidate[] = [
  { model: "openai/gpt-4.1-mini", reasoningEffort: "medium" },
  { model: "anthropic/claude-sonnet-4-6", reasoningEffort: "medium" },
];

const SWE: RouterEval = {
  id: "evl_swe",
  name: "SWE-bench Verified",
  description: "Fixes real software issues.",
  min_score: 0,
  max_score: 100,
  scores: CANDIDATES.map((candidate, index) => ({ model_id: candidate.model, score: 70 - index })),
};
const LEGAL: RouterEval = {
  id: "evl_public_legal",
  name: "LegalBench",
  description: "Legal reasoning.",
  min_score: 0,
  max_score: 100,
  scores: CANDIDATES.map((candidate, index) => ({ model_id: candidate.model, score: 50 + index })),
};

const JEV_CONFIG = {
  apiKey: "ts-key",
  endpoint: "https://api.typesafe.ai/v1",
  model: "jev-latest",
  timeoutMs: 5_000,
};

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

function credentials(overrides: Partial<ResolvedRouter> = {}): ResolvedRouter {
  return {
    router_id: "rtr_test",
    organization_id: "org_test",
    api_key_id: null,
    attributed_user_id: null,
    enabled_models: CANDIDATES.map((candidate) => candidate.model),
    provider_keys: {},
    evals: [SWE],
    public_eval_catalog: [
      {
        ...LEGAL,
        source_id: "vals_ai",
        source_name: "Vals AI",
        source_url: "https://example.test",
        harness: "vals",
        updated_at: "2026-09-01T00:00:00Z",
      },
    ],
    model_fallback_enabled: false,
    ...overrides,
  };
}

function recordingBackend(overrides: Partial<SelectorBackend> = {}): {
  backend: SelectorBackend;
  runs: SelectorAdapterArgs[];
} {
  const runs: SelectorAdapterArgs[] = [];
  return {
    runs,
    backend: {
      selectorModel: "stub",
      contextWindowChars: async () => 100_000,
      select: async (args): Promise<SelectorRun> => {
        runs.push(args);
        return {
          decision: { selectedModel: CANDIDATES[0]!.model, reasoningEffort: "medium", reason: "stub" },
          selectorModel: args.selectorModel,
          candidates: args.candidates,
          selectorInput: args.selectorInput,
          selectorRequest: args.selectorRequest,
          outputText: "stub",
          usage: null,
          latencyMs: 1,
        };
      },
      ...overrides,
    },
  };
}

function resolution(candidates = CANDIDATES) {
  return resolveStrategyCandidates({
    strategy: "dari",
    candidates,
    costEstimates: [],
    modelPrices: {},
  });
}

test("filters the router's cards plus the public catalog through Jev before selection", async () => {
  let body: Record<string, unknown> | undefined;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe("https://api.typesafe.ai/v1/systemone");
    body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    return Response.json({
      model: "jev-1.13.0",
      answers: {
        evl_swe: { type: "noul", noul: 0.12 },
        evl_public_legal: { type: "noul", noul: 0.88 },
      },
      usage: { input_tokens: 700, output_tokens: 40 },
    });
  }) as typeof fetch;
  const { backend, runs } = recordingBackend({ evalRelevance: JEV_CONFIG });

  const routed = await routeDecision({
    selectorMessages: [{ role: "user", content: "Summarize this contract's indemnity clause." }],
    resolution: resolution(),
    credentials: credentials(),
    conversationId: "conv_1",
    selectorBackend: backend,
  });

  expect(Object.keys(body!.questions as object)).toEqual(["evl_swe", "evl_public_legal"]);
  expect((body!.state as { task: unknown }).task).toEqual({
    role: "user",
    content: "Summarize this contract's indemnity clause.",
  });
  // The public card Jev kept replaces the router's curated card.
  expect(runs).toHaveLength(1);
  expect(runs[0]!.evals?.map((card) => card.id)).toEqual(["evl_public_legal"]);
  expect(runs[0]!.selectorInput.imported_evals.map((card) => card.id)).toEqual(["evl_public_legal"]);
  expect(routed.details).toEqual({
    eval_relevance: {
      model: "jev-1.13.0",
      cards: [
        { id: "evl_swe", name: "SWE-bench Verified", relevance: 0.12, kept: false },
        { id: "evl_public_legal", name: "LegalBench", relevance: 0.88, kept: true },
      ],
      usage: { input_tokens: 700, output_tokens: 40 },
    },
  });
});

test("skips relevance when only one candidate can serve the request", async () => {
  globalThis.fetch = (async (_input: RequestInfo | URL): Promise<Response> => {
    throw new Error("must not call Jev");
  }) as typeof fetch;
  const { backend, runs } = recordingBackend({ evalRelevance: JEV_CONFIG });
  const routed = await routeDecision({
    selectorMessages: [{ role: "user", content: "hello" }],
    resolution: resolution([CANDIDATES[0]!]),
    credentials: credentials(),
    conversationId: "conv_1",
    selectorBackend: backend,
  });
  expect(routed.decision.selectedModel).toBe(CANDIDATES[0]!.model);
  expect(runs).toHaveLength(1);
  expect(routed.details).toBeUndefined();
});

test("backends without eval relevance see the organization's cards as given", async () => {
  globalThis.fetch = (async (_input: RequestInfo | URL): Promise<Response> => {
    throw new Error("must not call Jev");
  }) as typeof fetch;
  const { backend, runs } = recordingBackend();
  const routed = await routeDecision({
    selectorMessages: [{ role: "user", content: "hello" }],
    resolution: resolution(),
    credentials: credentials(),
    conversationId: "conv_1",
    selectorBackend: backend,
  });
  expect(runs[0]!.evals?.map((card) => card.id)).toEqual(["evl_swe"]);
  expect(routed.details).toBeUndefined();
});

test("degrades to the organization's cards when Jev fails, without logging its body", async () => {
  globalThis.fetch = (async (_input: RequestInfo | URL) =>
    new Response("provider secret: sk-sensitive-value-123456", { status: 503 })) as typeof fetch;
  const logged: string[] = [];
  const originalError = console.error;
  console.error = (...parts: unknown[]) => {
    logged.push(parts.map(String).join(" "));
  };
  try {
    const { backend, runs } = recordingBackend({ evalRelevance: JEV_CONFIG });
    const routed = await routeDecision({
      selectorMessages: [{ role: "user", content: "hello" }],
      resolution: resolution(),
      credentials: credentials(),
      conversationId: "conv_1",
      selectorBackend: backend,
    });
    expect(runs).toHaveLength(1);
    expect(runs[0]!.evals?.map((card) => card.id)).toEqual(["evl_swe"]);
    expect(routed.details).toEqual({ eval_relevance: { error: "eval_relevance_failed" } });
    expect(logged.join("\n")).not.toContain("sk-sensitive-value-123456");
  } finally {
    console.error = originalError;
  }
});

test("requires the Jev key and filters evals before the selector chain", () => {
  const grpo = {
    DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
    DARI_ROUTING_GRPO_POLICY_ENDPOINT: "https://policy.test/v1",
    DARI_ROUTING_GRPO_POLICY_TOKEN: "token",
    DARI_ROUTING_GRPO_POLICY_MODEL: "router-grpo",
  };
  expect(() => selectorBackendFromEnvironment(grpo)).toThrow(
    "DARI_ROUTING_JEV_API_KEY is required.",
  );
  const selectorBackend = selectorBackendFromEnvironment({
    ...grpo,
    DARI_ROUTING_JEV_API_KEY: "ts-key",
  });
  expect(selectorBackend.evalRelevance).toMatchObject({
    apiKey: "ts-key",
    endpoint: "https://api.typesafe.ai/v1",
    model: "jev-latest",
  });
});

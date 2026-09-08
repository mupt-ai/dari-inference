import {
  buildSelectorRequest,
  type ChatCompletionRequest,
  type RoutingCandidate,
} from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import {
  handleRequest,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";
import type { SelectorBackend, SelectorRun } from "../strategies/routing";
import { drainBackgroundTelemetry } from "../telemetry/background";

const TWO_CANDIDATES: RoutingCandidate[] = [
  { model: "openai/gpt-5.6-sol", reasoningEffort: "high" },
  { model: "anthropic/claude-sonnet-5", reasoningEffort: "medium" },
];

function mockGrpoBackend(selectImpl: (candidates: RoutingCandidate[]) => SelectorRun): SelectorBackend {
  return {
    selectorModel: "dari-test-policy",
    contextWindowChars: async () => 32_000,
    select: async (args) => selectImpl(args.candidates),
  };
}

function firstCandidateRun(
  candidates: RoutingCandidate[],
  overrides: Partial<SelectorRun> = {},
): SelectorRun {
  return {
    decision: {
      selectedModel: candidates[0]!.model,
      reasoningEffort: candidates[0]!.reasoningEffort,
      reason: "Policy selected the first candidate.",
    },
    selectorModel: "dari-test-policy",
    candidates,
    selectorInput: {} as never,
    selectorRequest: {} as never,
    outputText: "",
    usage: null,
    latencyMs: 0,
    ...overrides,
  };
}

function mockDefaultRouterResolve(overrides: Record<string, unknown> = {}): void {
  globalThis.fetch = routerFetchMock({
    expectedRouterId: "default",
    resolveResponse: { ...routerBase, router_id: "default", ...overrides },
  });
}

function selectorRequestBody(candidates: RoutingCandidate[]): ChatCompletionRequest {
  const { selectorRequest } = buildSelectorRequest({
    candidates,
    evals: [],
    previousDecision: undefined,
    costEstimates: undefined,
    messages: [{ role: "user", content: "hello" }],
    selectorModel: "dari/auto-router",
    modelFallbackEnabled: false,
  });
  return selectorRequest;
}

function postAutoRouterSelect(
  body: ChatCompletionRequest,
  authorization = "Bearer dak_router",
): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/v1/auto-router/select", {
      method: "POST",
      headers: { Authorization: authorization, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

function rawSelectorInput(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    candidate_pairs: [
      { model: "openai/gpt-5.6-sol", thinking_level: "high" },
      { model: "anthropic/claude-sonnet-5", thinking_level: "medium" },
    ],
    imported_evals: [],
    previous_decision: null,
    cost_estimates: null,
    messages: [{ role: "user", content: "hello" }],
    ...overrides,
  };
}

function selectorInputBody(selectorInput: Record<string, unknown>): ChatCompletionRequest {
  return {
    model: "dari/auto-router",
    messages: [
      { role: "system", content: "system prompt" },
      { role: "user", content: JSON.stringify(selectorInput) },
    ],
  };
}

test("auto-router select returns a routing decision for multiple candidates", async () => {
  testState.grpoPolicyBackend = mockGrpoBackend((cands) =>
    firstCandidateRun(cands, {
      outputText: "<think>reasoning trace here</think>{\"action\":\"A\"}",
      usage: { input: 100, output: 10 },
      latencyMs: 42,
    }),
  );
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(200);
  const parsed = JSON.parse(await response.text());
  expect(parsed.selected_model).toBe("openai/gpt-5.6-sol");
  expect(parsed.reasoning_effort).toBe("high");
  expect(parsed.reason).toBe("Policy selected the first candidate.");
  expect(parsed.thinking).toBe("reasoning trace here");
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0]!.body).toMatchObject({
    provider: "dari",
    model: "dari/auto-router",
    router_id: "auto-router",
  });
});

test("auto-router select bills and returns a decision for a single candidate", async () => {
  let selectCalled = false;
  testState.grpoPolicyBackend = mockGrpoBackend((cands) => {
    selectCalled = true;
    return firstCandidateRun(cands, {
      decision: {
        selectedModel: cands[0]!.model,
        reasoningEffort: cands[0]!.reasoningEffort,
        reason: "The router has only one compatible model/thinking-level pair.",
      },
    });
  });
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(
    selectorRequestBody([{ model: "openai/gpt-5.6-sol", reasoningEffort: "high" }]),
  );

  expect(response.status).toBe(200);
  const parsed = JSON.parse(await response.text());
  expect(parsed.selected_model).toBe("openai/gpt-5.6-sol");
  expect(parsed.reasoning_effort).toBe("high");
  expect(selectCalled).toBe(true);
  expect(testState.usageCalls).toHaveLength(1);
});

test("auto-router select admits with a non-counting selection kind and returns its request id", async () => {
  testState.grpoPolicyBackend = mockGrpoBackend((cands) => firstCandidateRun(cands));
  let admission: unknown;
  globalThis.fetch = routerFetchMock({
    expectedRouterId: "default",
    resolveBodyCheck: (body) => {
      admission = body.admission;
    },
    resolveResponse: { ...routerBase, router_id: "default" },
  });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(200);
  const requestId = response.headers.get("X-Request-Id");
  expect(requestId).toMatch(/^[0-9a-f-]{36}$/);
  expect(admission).toEqual({ request_id: requestId, kind: "auto_router_selection" });
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0]?.body).toMatchObject({
    provider_request_id: `auto-router-${requestId}`,
    billing_policy_version: "legacy",
    admitted_at: "2026-08-31T00:00:00.123456+00:00",
  });
  expect(testState.billingFinalizationPayloads).toHaveLength(0);
});

const SAVINGS_STAMP = {
  billing_policy_version: "savings_v1",
  admitted_at: "2026-08-31T00:00:00.123456+00:00",
};

test("auto-router select charges savings_v1 organizations one selection finalization", async () => {
  testState.grpoPolicyBackend = mockGrpoBackend((cands) => firstCandidateRun(cands));
  mockDefaultRouterResolve(SAVINGS_STAMP);

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(200);
  expect(JSON.parse(await response.text()).selected_model).toBe("openai/gpt-5.6-sol");
  expect(testState.usageCalls).toHaveLength(0);
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    request_id: response.headers.get("X-Request-Id"),
    organization_id: "org_1",
    billing_policy_version: "savings_v1",
    terminal_outcome: "selection",
    provider_attempts: [],
    benchmark_replay_cost_usd: null,
    benchmark_pricing_known: false,
    admitted_at: SAVINGS_STAMP.admitted_at,
  });
});

test("auto-router select withholds the decision when the selection charge cannot be enqueued", async () => {
  testState.grpoPolicyBackend = mockGrpoBackend((cands) => firstCandidateRun(cands));
  const baseFetch = routerFetchMock({
    expectedRouterId: "default",
    resolveResponse: { ...routerBase, router_id: "default", ...SAVINGS_STAMP },
  });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("cloudtasks.googleapis.com")) return new Response(null, { status: 400 });
    if (url.endsWith("/internal/tasks/routing-billing/finalize")) {
      return new Response(null, { status: 500 });
    }
    return baseFetch(input, init);
  }) as unknown as typeof fetch;

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(503);
  expect(await response.json()).toMatchObject({
    error: { code: "billing_finalization_failed" },
  });
  expect(testState.usageCalls).toHaveLength(0);
  expect(testState.billingFinalizationPayloads).toHaveLength(0);
});

test("auto-router select closes a failed savings_v1 selection with a zero-charge terminal", async () => {
  mockDefaultRouterResolve(SAVINGS_STAMP);

  const response = await postAutoRouterSelect({
    ...selectorRequestBody(TWO_CANDIDATES),
    messages: [{ role: "user", content: JSON.stringify(rawSelectorInput({ candidate_pairs: [] })) }],
  });
  await drainBackgroundTelemetry();

  expect(response.status).toBe(400);
  expect(testState.usageCalls).toHaveLength(0);
  expect(testState.billingFinalizationPayloads).toHaveLength(1);
  expect(testState.billingFinalizationPayloads[0]).toMatchObject({
    request_id: response.headers.get("X-Request-Id"),
    terminal_outcome: "provider_failed",
    provider_attempts: [],
    benchmark_pricing_known: false,
  });
});

test("auto-router select rejects credit-exhausted orgs before the policy runs", async () => {
  let selectCalled = false;
  testState.grpoPolicyBackend = mockGrpoBackend((cands) => {
    selectCalled = true;
    return firstCandidateRun(cands);
  });
  mockDefaultRouterResolve({ credit_exhausted: true, org_credits_exhausted: true });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(402);
  const body = await response.json();
  expect(body.error.code).toBe("credit_exhausted");
  expect(selectCalled).toBe(false);
  expect(testState.usageCalls).toHaveLength(0);
});

test("auto-router select rejects credit-exhausted orgs even with BYOK provider keys", async () => {
  let selectCalled = false;
  testState.grpoPolicyBackend = mockGrpoBackend((cands) => {
    selectCalled = true;
    return firstCandidateRun(cands);
  });

  mockDefaultRouterResolve({
    credit_exhausted: false,
    org_credits_exhausted: true,
    provider_key_sources: { openai: "user", anthropic: "user" },
  });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(402);
  const body = await response.json();
  expect(body.error.code).toBe("credit_exhausted");
  expect(body.error.message).toBe("Organization credits are exhausted.");
  expect(selectCalled).toBe(false);
  expect(testState.usageCalls).toHaveLength(0);
});

test("auto-router select rejects requests without candidates", async () => {
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(
    selectorInputBody({ candidate_pairs: [] }),
  );

  expect(response.status).toBe(400);
});

test("auto-router select rejects a null candidate pair entry", async () => {
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(
    selectorInputBody(
      rawSelectorInput({
        candidate_pairs: [null, { model: "openai/gpt-5.6-sol", thinking_level: "high" }],
      }),
    ),
  );

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.param).toBe("candidate_pairs[0]");
});

test("auto-router select rejects non-array request messages", async () => {
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect({
    model: "dari/auto-router",
    messages: "hello",
  } as never);

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.param).toBe("messages");
});

test("auto-router select rejects malformed previous_decision fields", async () => {
  mockDefaultRouterResolve();

  const badThinkingLevel = await postAutoRouterSelect(
    selectorInputBody(
      rawSelectorInput({
        previous_decision: { model: "openai/gpt-5.6-sol", thinking_level: "ultra", reason: "r" },
      }),
    ),
  );
  expect(badThinkingLevel.status).toBe(400);
  expect((await badThinkingLevel.json()).error.param).toBe("previous_decision.thinking_level");

  const badModel = await postAutoRouterSelect(
    selectorInputBody(
      rawSelectorInput({
        previous_decision: { model: 42, thinking_level: "high", reason: "r" },
      }),
    ),
  );
  expect(badModel.status).toBe(400);
  expect((await badModel.json()).error.param).toBe("previous_decision.model");

  const badReason = await postAutoRouterSelect(
    selectorInputBody(
      rawSelectorInput({
        previous_decision: { model: "openai/gpt-5.6-sol", thinking_level: "high", reason: 7 },
      }),
    ),
  );
  expect(badReason.status).toBe(400);
  expect((await badReason.json()).error.param).toBe("previous_decision.reason");
});

test("auto-router select rejects duplicate candidate pairs", async () => {
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(
    selectorInputBody(
      rawSelectorInput({
        candidate_pairs: [
          { model: "openai/gpt-5.6-sol", thinking_level: "high" },
          { model: "openai/gpt-5.6-sol", thinking_level: "high" },
        ],
      }),
    ),
  );

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.param).toBe("candidate_pairs[1]");
});

test("auto-router select rejects malformed imported_evals and cost_estimates", async () => {
  mockDefaultRouterResolve();

  const badEvals = await postAutoRouterSelect(
    selectorInputBody(rawSelectorInput({ imported_evals: [{ name: 42, scores: [] }] })),
  );
  expect(badEvals.status).toBe(400);
  expect((await badEvals.json()).error.message).toContain("Selector input is invalid");

  const badCosts = await postAutoRouterSelect(
    selectorInputBody(rawSelectorInput({ cost_estimates: "bogus" })),
  );
  expect(badCosts.status).toBe(400);
  expect((await badCosts.json()).error.message).toContain("Selector input is invalid");
});

test("auto-router select rejects custom routing rules", async () => {
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(
    selectorInputBody(rawSelectorInput({ custom_rules: [], default_target: null })),
  );

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.code).toBe("custom_rules_not_supported");
});

test("auto-router select applies the GRPO backend's prepareMessages to the selector input", async () => {
  let receivedMessages: unknown;
  testState.grpoPolicyBackend = {
    selectorModel: "dari-test-policy",
    contextWindowChars: async () => 32_000,
    prepareMessages: (messages) => [
      { role: "system", content: `compacted ${messages.length} messages` },
    ],
    select: async (args) => {
      receivedMessages = (args.selectorInput as { messages?: unknown }).messages;
      return firstCandidateRun(args.candidates, { selectorInput: args.selectorInput });
    },
  };
  mockDefaultRouterResolve();

  const response = await postAutoRouterSelect(
    selectorInputBody(
      rawSelectorInput({
        messages: [
          { role: "user", content: "first" },
          { role: "assistant", content: "second" },
        ],
      }),
    ),
  );

  expect(response.status).toBe(200);
  expect(receivedMessages).toEqual([{ role: "system", content: "compacted 2 messages" }]);
});

test("auto-router select rejects requests without a valid API key", async () => {
  const response = await handleRequest(
    new Request("https://routing.test/v1/auto-router/select", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(selectorRequestBody(TWO_CANDIDATES)),
    }),
  );

  expect(response.status).toBe(401);
});

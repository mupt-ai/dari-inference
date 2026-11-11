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
import type { SelectorBackend, SelectorRun } from "@mupt-ai/dari-gateway/strategies/routing";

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

function mockAutoRouterAuthorize(
  overrides: Record<string, unknown> = {},
  onAuthorize: (body: Record<string, unknown>) => void = () => {},
): void {
  // Any router resolve fails the test: selection never resolves a router.
  const otherInternal = routerFetchMock({ expectedRouterId: "none", resolveResponse: routerBase });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (!String(input).endsWith("/internal/routing/auto-router/authorize")) {
      return await otherInternal(input, init);
    }
    onAuthorize(JSON.parse(String(init?.body)));
    if (overrides.status === 401) return Response.json({ detail: "Invalid Dari API key." }, { status: 401 });
    return Response.json({
      organization_id: routerBase.organization_id,
      autorouting_enabled: true,
      credit_exhausted: false,
      ...overrides,
    });
  }) as typeof fetch;
}

function selectorRequestBody(candidates: RoutingCandidate[]): ChatCompletionRequest {
  const { selectorRequest } = buildSelectorRequest({
    candidates,
    evals: [],
    previousDecision: undefined,
    costEstimates: undefined,
    messages: [{ role: "user", content: "hello" }],
    selectorModel: "dari/auto-router",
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
  testState.dariBackend = mockGrpoBackend((cands) =>
    firstCandidateRun(cands, {
      outputText: "<think>reasoning trace here</think>{\"action\":\"A\"}",
      usage: { input: 100, output: 10 },
      latencyMs: 42,
    }),
  );
  mockAutoRouterAuthorize();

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
  testState.dariBackend = mockGrpoBackend((cands) => {
    selectCalled = true;
    return firstCandidateRun(cands, {
      decision: {
        selectedModel: cands[0]!.model,
        reasoningEffort: cands[0]!.reasoningEffort,
        reason: "The router has only one compatible model/thinking-level pair.",
      },
    });
  });
  mockAutoRouterAuthorize();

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

test("auto-router select returns its request id and bills the selection with it", async () => {
  testState.dariBackend = mockGrpoBackend((cands) => firstCandidateRun(cands));
  let authorizeBody: Record<string, unknown> | undefined;
  mockAutoRouterAuthorize({}, (body) => {
    authorizeBody = body;
  });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(200);
  const requestId = response.headers.get("X-Request-Id");
  expect(requestId).toMatch(/^[0-9a-f-]{36}$/);
  expect(authorizeBody).toEqual({ api_key: "dak_router" });
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0]?.body).toMatchObject({
    provider_request_id: `auto-router-${requestId}`,
    total_cost_usd: "0.01",
  });
  expect(testState.usageCalls[0]?.body).not.toHaveProperty("billing_policy_version");
});

test("auto-router select rejects credit-exhausted orgs", async () => {
  let selectCalled = false;
  testState.dariBackend = mockGrpoBackend((cands) => {
    selectCalled = true;
    return firstCandidateRun(cands);
  });

  mockAutoRouterAuthorize({ credit_exhausted: true });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(402);
  const body = await response.json();
  expect(body.error.code).toBe("credit_exhausted");
  expect(body.error.message).toBe("Organization credits are exhausted.");
  expect(selectCalled).toBe(false);
  expect(testState.usageCalls).toHaveLength(0);
});

test("auto-router select rejects requests without candidates", async () => {
  mockAutoRouterAuthorize();

  const response = await postAutoRouterSelect(
    selectorInputBody({ candidate_pairs: [] }),
  );

  expect(response.status).toBe(400);
});

test("auto-router select rejects a null candidate pair entry", async () => {
  mockAutoRouterAuthorize();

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
  mockAutoRouterAuthorize();

  const response = await postAutoRouterSelect({
    model: "dari/auto-router",
    messages: "hello",
  } as never);

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.param).toBe("messages");
});

test("auto-router select rejects malformed previous_decision fields", async () => {
  mockAutoRouterAuthorize();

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
  mockAutoRouterAuthorize();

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
  mockAutoRouterAuthorize();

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
  mockAutoRouterAuthorize();

  const response = await postAutoRouterSelect(
    selectorInputBody(rawSelectorInput({ custom_rules: [], default_target: null })),
  );

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.code).toBe("custom_rules_not_supported");
});

test("auto-router select applies the GRPO backend's prepareMessages to the selector input", async () => {
  let receivedMessages: unknown;
  testState.dariBackend = {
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
  mockAutoRouterAuthorize();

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

test("auto-router select requires the Autorouting plan", async () => {
  let selectCalled = false;
  testState.dariBackend = mockGrpoBackend((cands) => {
    selectCalled = true;
    return firstCandidateRun(cands);
  });
  mockAutoRouterAuthorize({ autorouting_enabled: false });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES));

  expect(response.status).toBe(402);
  expect((await response.json()).error.code).toBe("autorouting_plan_required");
  expect(selectCalled).toBe(false);
  expect(testState.usageCalls).toHaveLength(0);
});

test("auto-router select rejects a key the control plane does not recognize", async () => {
  mockAutoRouterAuthorize({ status: 401 });

  const response = await postAutoRouterSelect(selectorRequestBody(TWO_CANDIDATES), "Bearer dak_unknown");

  expect(response.status).toBe(401);
  expect(testState.usageCalls).toHaveLength(0);
});

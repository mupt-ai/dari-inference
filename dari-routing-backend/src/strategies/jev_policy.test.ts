import { resolveJevConfig, type RoutingCandidate } from "@mupt-ai/dari-router/policy-engine";
import { afterEach, expect, test } from "bun:test";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { createJevPolicySelectorBackend } from "./jev_policy";
import { selectModel, selectorTraceFromError } from "@mupt-ai/dari-gateway/strategies/routing";
import { selectorBackendFromEnvironment } from "./selector_backends";

const CANDIDATES: RoutingCandidate[] = [
  { model: "openai/gpt-4.1-mini", reasoningEffort: "medium" },
  { model: "anthropic/claude-sonnet-4-6", reasoningEffort: "medium" },
];

const SESSION_ID = "jev-test-conversation";

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

function jevResponse(actions: readonly string[], action: string, lease: string): Record<string, unknown> {
  return {
    model: "jev-1.13.0",
    answers: {
      action: {
        type: "choice",
        choice: action,
        confidence: 0.61,
        probabilities: Object.fromEntries(
          actions.map((entry) => [entry, entry === action ? 0.8 : 0.2]),
        ),
      },
      lease: {
        type: "choice",
        choice: lease,
        confidence: 0.4,
        probabilities: { "5": 0.3, "10": 0.6, "30": 0.1 },
      },
    },
    usage: { input_tokens: 900, output_tokens: 60 },
  };
}

test("routes Dari selection through an anonymized Jev request and honors its lease", async () => {
  const selectorBackend = createJevPolicySelectorBackend(resolveJevConfig({ apiKey: "ts-key" }));
  let body: Record<string, unknown> | undefined;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe("https://api.typesafe.ai/v1/systemone");
    expect(new Headers(init?.headers).get("authorization")).toBe("Bearer ts-key");
    const parsed = JSON.parse(String(init?.body)) as Record<string, unknown>;
    body = parsed;
    const actions = Object.keys(
      (parsed.questions as { action: { criteria: Record<string, unknown> } }).action.criteria,
    );
    return Response.json(jevResponse(actions, actions[0]!, "10"));
  }) as typeof fetch;

  expect(await selectorBackend.negotiatedLeaseTurns!()).toEqual([5, 10, 30]);
  const run = await selectModel({
    messages: [{ role: "user", content: "fix this deadlock" }],
    candidates: CANDIDATES,
    sessionId: SESSION_ID,
    selectorBackend,
  });

  expect(body?.model).toBe("jev-latest");
  const state = body?.state as Record<string, unknown>;
  expect(state).not.toHaveProperty("task");
  expect(state.conversation).toEqual([{ role: "user", content: "fix this deadlock" }]);
  expect(state.lease_history).toEqual([]);
  // The letters are session-stable and the request carries no identity.
  expect(state.previous_action).toBeNull();
  for (const candidate of CANDIDATES) {
    expect(JSON.stringify(body)).not.toContain(candidate.model);
  }

  expect(run.decision.leaseTurnsRemaining).toBe(9);
  expect(run.decision.reason).toMatch(/^Jev selected Action [A-Z] /);
  expect(run.decision.reason).not.toContain(run.decision.selectedModel);
  expect(CANDIDATES.map((candidate) => candidate.model)).toContain(run.decision.selectedModel);
  expect(run.selectorModel).toBe("typesafe/jev-1.13.0");
  expect(run.usage).toMatchObject({
    input: 900,
    output: 60,
    selected_lease_turns: 10,
    action_confidence: 0.61,
  });

  // Same conversation, same letters: a second selection with the same
  // permutation answers consistently.
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const repeat = JSON.parse(String(init?.body)) as typeof body;
    const actions = Object.keys(
      (repeat!.questions as { action: { criteria: Record<string, unknown> } }).action.criteria,
    );
    return Response.json(jevResponse(actions, actions[0]!, "5"));
  }) as typeof fetch;
  const second = await selectModel({
    messages: [{ role: "user", content: "fix this deadlock" }],
    candidates: CANDIDATES,
    sessionId: SESSION_ID,
    selectorBackend,
  });
  expect(second.decision.selectedModel).toBe(run.decision.selectedModel);
  expect(second.decision.leaseTurnsRemaining).toBe(4);
});

test("refuses to route without lease context", async () => {
  const selectorBackend = createJevPolicySelectorBackend(resolveJevConfig({ apiKey: "ts-key" }));
  const error = await selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: CANDIDATES,
    leaseContextEnabled: false,
    selectorBackend,
  }).catch((caught: unknown) => caught);
  expect(error).toBeInstanceOf(HttpError);
  expect((error as HttpError).message).toContain("requires lease context");
});

test("bypasses Jev for a single candidate", async () => {
  const selectorBackend = createJevPolicySelectorBackend(resolveJevConfig({ apiKey: "ts-key" }));
  globalThis.fetch = (async (_input: RequestInfo | URL): Promise<Response> => {
    throw new Error("must not call Jev");
  }) as typeof fetch;
  const run = await selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: [CANDIDATES[0]!],
    selectorBackend,
  });
  expect(run.decision.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(run.usage).toEqual({ policy_bypassed: "single_candidate" });
});

test("maps transport failures and malformed answers onto the selector error contract", async () => {
  const selectorBackend = createJevPolicySelectorBackend(resolveJevConfig({ apiKey: "ts-key" }));
  globalThis.fetch = (async (_input: RequestInfo | URL) =>
    new Response("nope", { status: 503 })) as typeof fetch;
  const transport = await selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: CANDIDATES,
    selectorBackend,
  }).catch((caught: unknown) => caught);
  expect(transport).toBeInstanceOf(HttpError);
  expect((transport as HttpError).code).toBe("selector_execution_failed");

  globalThis.fetch = (async (_input: RequestInfo | URL) =>
    Response.json(jevResponse(["A", "B"], "C", "10"))) as typeof fetch;
  const malformed = await selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: CANDIDATES,
    sessionId: SESSION_ID,
    selectorBackend,
  }).catch((caught: unknown) => caught);
  expect(malformed).toBeInstanceOf(HttpError);
  expect((malformed as HttpError).code).toBe("selector_invalid_candidate");
  const trace = selectorTraceFromError(malformed);
  expect(trace?.selectorModel).toBe("typesafe/jev-latest");
  expect(trace?.usage).toEqual({ input: 900, output: 60, totalTokens: 960 });
});

test("Dari selection falls back to Jev when the policy endpoint is down", async () => {
  const selectorBackend = selectorBackendFromEnvironment({
    DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
    DARI_ROUTING_GRPO_POLICY_ENDPOINT: "https://policy.example.test",
    DARI_ROUTING_GRPO_POLICY_TOKEN: "policy-secret",
    DARI_ROUTING_GRPO_POLICY_MODEL: "router-grpo-fullctx150-nf4",
    DARI_ROUTING_GRPO_POLICY_MAX_PROMPT_TOKENS: "32768",
    DARI_ROUTING_JEV_API_KEY: "ts-key",
  });
  const called: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    called.push(new URL(url).host);
    if (url === "https://api.typesafe.ai/v1/systemone") {
      const parsed = JSON.parse(String(init?.body)) as {
        questions: { action: { criteria: Record<string, unknown> } };
      };
      const actions = Object.keys(parsed.questions.action.criteria);
      return Response.json(jevResponse(actions, actions[0]!, "10"));
    }
    return new Response("policy down", { status: 503 });
  }) as typeof fetch;

  const run = await selectModel({
    messages: [{ role: "user", content: "fix this deadlock" }],
    candidates: CANDIDATES,
    sessionId: SESSION_ID,
    selectorBackend,
  });

  expect(called).toContain("policy.example.test");
  expect(called.at(-1)).toBe("api.typesafe.ai");
  expect(run.selectorModel).toBe("typesafe/jev-1.13.0");
  expect(run.decision.reason).toStartWith("Policy unavailable; typesafe/jev-latest fallback: Jev selected");
});

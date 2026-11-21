import { afterEach, expect, test } from "bun:test";

import { createGrpoPolicySelectorBackend } from "./grpo_policy";
import { parseGrpoPolicyCompletion } from "./grpo_policy_response";
import { selectModel, selectorTraceFromError } from "@mupt-ai/dari-gateway/strategies/routing";
import { selectorBackendFromEnvironment, selectorBackendOrUnconfigured } from "./selector_backends";

const policyModel = "router-grpo-fullctx150-nf4";
const policyRevision = "eda01bf907bdf10556d60dbaaf56062ba276319d";
const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

test("routes Dari selection through an authenticated GRPO policy request", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test/",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let policyBody: Record<string, unknown> | undefined;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(new Headers(init?.headers).get("authorization")).toBe(
      "Bearer policy-secret",
    );
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    expect(String(input)).toBe("https://policy.example.test/chat/completions");
    policyBody = JSON.parse(String(init?.body));
    const actions = policyActions(policyBody);
    return Response.json(
      policyResponse(JSON.stringify({ action: actions[0] })),
    );
  }) as typeof fetch;

  const candidates = mediumCandidates(
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
    "fireworks/deepseek-ai/DeepSeek-V4-Flash",
  );
  const run = await selectModel({
    messages: [{ role: "user", content: "fix this deadlock" }],
    candidates,
    selectorBackend,
  });

  expect(
    candidates.some(
      (candidate) =>
        candidate.model === run.decision.selectedModel &&
        candidate.reasoningEffort === run.decision.reasoningEffort,
    ),
  ).toBe(true);
  expect(run.decision.reason).toBe("Policy selected Action A.");
  expect(run.decision.reason).not.toContain(run.decision.selectedModel);
  expect(run.selectorModel).toBe(
    "grpo-policy/router-grpo-fullctx150-nf4@eda01bf907bd",
  );
  expect(run.usage).toMatchObject({
    policy_model: policyModel,
    policy_revision: policyRevision,
    completion_token_count: 3,
  });
  expect(policyBody).toMatchObject({ model: policyModel, temperature: 0 });
  const serializedPrompt = JSON.stringify(policyBody?.messages);
  expect(serializedPrompt).toContain("## Action A");
  for (const candidate of candidates) {
    expect(serializedPrompt).not.toContain(candidate.model);
  }
});

test("refuses selection when lease context is disabled on the router", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  globalThis.fetch = (async (_input: RequestInfo | URL): Promise<Response> => {
    throw new Error("the policy endpoint must not be called for a disabled router");
  }) as typeof fetch;

  const run = selectModel({
    messages: [{ role: "user", content: "fix this deadlock" }],
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    leaseContextEnabled: false,
    selectorBackend,
  });

  await expect(run).rejects.toMatchObject({
    status: 500,
    code: "configuration_error",
    message: expect.stringContaining("requires lease context"),
  });
});

test("keeps anonymous action assignments stable within one conversation", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/models")) return Response.json(modelsAdvertisement());
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    return Response.json(policyResponse(JSON.stringify({ action: policyActions(body)[0] })));
  }) as typeof fetch;
  const candidates = mediumCandidates(
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-6",
    "fireworks/deepseek-ai/DeepSeek-V4-Flash",
  );

  const selected = await Promise.all(
    Array.from({ length: 5 }, async () =>
      (await selectModel({
        messages: [{ role: "user", content: "fix this deadlock" }],
        candidates,
        sessionId: "conversation-stable-actions",
        selectorBackend,
      })).decision.selectedModel
    ),
  );

  expect(new Set(selected).size).toBe(1);
});

test("caps an oversized user message within the 65K policy limit", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    return Response.json(
      policyResponse(JSON.stringify({ action: policyActions(body)[0] })),
    );
  }) as typeof fetch;

  const run = await selectModel({
    messages: [
      { role: "user", content: `large-original-task-${"x".repeat(300_000)}` },
      { role: "user", content: "fix this deadlock" },
    ],
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    selectorBackend,
  });

  const promptChars = JSON.stringify(run.selectorRequest.messages).length;
  expect(promptChars).toBeLessThanOrEqual(65_536 * 4);
  const sent = JSON.stringify(run.selectorInput.messages);
  expect(sent).toContain("large-original-task-");
  expect(sent).toContain("router history truncated");
  expect(sent).not.toContain("x".repeat(5_000));
  expect(run.selectorInput.messages.at(-1)?.content).toBe("fix this deadlock");
  expect(completions).toBe(1);
  expect(run.decision.selectedModel).toBeDefined();
});

test("compacts long policy history exactly like GRPO training", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let policyBody: Record<string, unknown> | undefined;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    policyBody = JSON.parse(String(init?.body));
    const actions = policyActions(policyBody);
    return Response.json(
      policyResponse(JSON.stringify({ action: actions[0] })),
    );
  }) as typeof fetch;

  const messages = [
    { role: "system", content: "coding-agent-instructions" },
    { role: "user", content: "original-task" },
    { role: "assistant", content: `old-context-${"a".repeat(200_000)}` },
    { role: "tool", content: `middle-context-${"b".repeat(200_000)}` },
    { role: "user", content: `latest-start-${"c".repeat(20_000)}-latest-end` },
  ];
  const run = await selectModel({
    messages,
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    selectorBackend,
  });

  const serializedPrompt = JSON.stringify(policyBody?.messages);
  expect(serializedPrompt).toContain("coding-agent-instructions");
  expect(serializedPrompt).not.toContain("<task>");
  expect(serializedPrompt).toContain("original-task");
  expect(serializedPrompt).toContain("Router-only compaction");
  expect(serializedPrompt).not.toContain("old-context-aaa");
  expect(serializedPrompt).not.toContain("middle-context-bbb");
  expect(serializedPrompt).toContain("latest-start");
  expect(serializedPrompt).toContain("latest-end");
  expect(serializedPrompt).toContain("router history truncated");
  expect(JSON.stringify(run.selectorInput.messages).length).toBeLessThan(
    17_000,
  );
  expect(JSON.stringify(messages).length).toBeGreaterThan(420_000);
});

test("an unconfigured selector chain fails each selection, not the service", async () => {
  const backend = selectorBackendOrUnconfigured({ DARI_ROUTING_SELECTOR_API_KEY: "sk-selector" });
  expect(backend.supportsSpeculativeRouting).toBe(false);
  for (const call of [backend.negotiatedLeaseTurns!, backend.contextWindowChars]) {
    await expect(call()).rejects.toThrow("DARI_ROUTING_JEV_API_KEY is required.");
  }
});

test("requires complete configuration for the production selector chain", () => {
  expect(() => selectorBackendFromEnvironment({})).toThrow(
    "DARI_ROUTING_SELECTOR_API_KEY is required.",
  );
  expect(() =>
    selectorBackendFromEnvironment({
      DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
    }),
  ).toThrow("DARI_ROUTING_JEV_API_KEY is required.");
  expect(() =>
    selectorBackendFromEnvironment({
      DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
      DARI_ROUTING_JEV_API_KEY: "ts-key",
    }),
  ).toThrow("DARI_ROUTING_GRPO_POLICY_ENDPOINT is required.");
  expect(() =>
    selectorBackendFromEnvironment({
      DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
      DARI_ROUTING_JEV_API_KEY: "ts-key",
      DARI_ROUTING_GRPO_POLICY_ENDPOINT: "https://policy.example.test",
    }),
  ).toThrow("DARI_ROUTING_GRPO_POLICY_TOKEN is required.");
  expect(() =>
    selectorBackendFromEnvironment({
      DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
      DARI_ROUTING_JEV_API_KEY: "ts-key",
      DARI_ROUTING_GRPO_POLICY_ENDPOINT: "https://policy.example.test",
      DARI_ROUTING_GRPO_POLICY_TOKEN: "policy-secret",
    }),
  ).toThrow("DARI_ROUTING_GRPO_POLICY_MODEL is required.");
});

test("constructs the selector chain at the environment boundary", () => {
  const selectorBackend = selectorBackendFromEnvironment({
    DARI_ROUTING_SELECTOR_API_KEY: "sk-selector",
    DARI_ROUTING_JEV_API_KEY: "ts-key",
    DARI_ROUTING_GRPO_POLICY_ENDPOINT: "https://policy.example.test",
    DARI_ROUTING_GRPO_POLICY_TOKEN: "policy-secret",
    DARI_ROUTING_GRPO_POLICY_MODEL: policyModel,
    DARI_ROUTING_GRPO_POLICY_MAX_PROMPT_TOKENS: "32768",
    DARI_ROUTING_GRPO_POLICY_TIMEOUT_MS: "30000",
  });

  expect(selectorBackend.selectorModel).toBe("grpo-policy");
});

test("negotiates a lease when the policy advertises turn commitments", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test/",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let policyBody: Record<string, unknown> | undefined;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement(true));
    }
    policyBody = JSON.parse(String(init?.body));
    const actions = policyActions(policyBody);
    return Response.json(
      policyResponse(JSON.stringify({ action: actions[0], turns: 10 }), 6),
    );
  }) as typeof fetch;

  const run = await selectModel({
    messages: [{ role: "user", content: "fix this deadlock" }],
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    selectorBackend,
  });

  const schema = (policyBody?.response_format as {
    json_schema: { schema: { properties: Record<string, unknown>; required: string[] } };
  }).json_schema.schema;
  expect(schema.required).toEqual(["action", "turns"]);
  expect(schema.properties.turns).toEqual({ type: "integer", enum: [5, 10, 30] });
  expect(run.decision.leaseTurnsRemaining).toBe(9);
  expect(run.decision.reason).toBe("Policy selected Action A.");
  expect(run.decision.reason).not.toContain(run.decision.selectedModel);
  expect(run.usage).toMatchObject({ selected_lease_turns: 10 });
});

test("sends cache-grouped action labels only when the policy advertises them", async () => {
  const candidates = [
    { model: "openai/gpt-6.1-sol", reasoningEffort: "low" as const },
    { model: "openai/gpt-6.1-sol", reasoningEffort: "high" as const },
    { model: "anthropic/claude-sonnet-4-6", reasoningEffort: "medium" as const },
  ];
  const actionsFor = async (cacheGroupedActions: boolean | undefined) => {
    const selectorBackend = createGrpoPolicySelectorBackend({
      endpoint: "https://policy.example.test",
      bearerToken: "policy-secret",
      model: policyModel,
    });
    let actions: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/models")) {
        return Response.json(modelsAdvertisement(false, false, cacheGroupedActions));
      }
      actions = policyActions(JSON.parse(String(init?.body)));
      return Response.json(policyResponse(JSON.stringify({ action: actions[0] })));
    }) as typeof fetch;
    await selectModel({
      messages: [{ role: "user", content: "fix this deadlock" }],
      candidates,
      selectorBackend,
      sessionId: "conversation-1",
    });
    return actions;
  };

  const grouped = await actionsFor(true);
  const solLetter = grouped.find((action) => action.endsWith(":low"))!.split(":")[0];
  expect(grouped).toContain(`${solLetter}:low`);
  expect(grouped).toContain(`${solLetter}:high`);
  expect(grouped.filter((action) => !action.includes(":"))).toHaveLength(1);
  expect(await actionsFor(undefined)).toEqual(["A", "B", "C"]);
  expect(await actionsFor(false)).toEqual(["A", "B", "C"]);
});

test("offers and states the lease menu the policy advertises", async () => {
  const menu = Array.from({ length: 196 }, (_, index) => index + 5);
  const bodyFor = async (leaseTurns: number[] | undefined) => {
    const selectorBackend = createGrpoPolicySelectorBackend({
      endpoint: "https://policy.example.test",
      bearerToken: "policy-secret",
      model: policyModel,
    });
    let body: Record<string, unknown> | undefined;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/models")) {
        return Response.json(modelsAdvertisement(true, false, undefined, leaseTurns));
      }
      body = JSON.parse(String(init?.body));
      return Response.json(policyResponse(JSON.stringify({ action: policyActions(body)[0], turns: 5 }), 6));
    }) as typeof fetch;
    await selectModel({
      messages: [{ role: "user", content: "fix this deadlock" }],
      candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"),
      selectorBackend,
    });
    const schema = (body?.response_format as {
      json_schema: { schema: { properties: { turns: { enum: number[] } } } };
    }).json_schema.schema;
    const system = (body?.messages as Array<{ content: string }>)[0]!.content;
    return { turns: schema.properties.turns.enum, system };
  };

  const advertised = await bodyFor(menu);
  expect(advertised.turns).toEqual(menu);
  expect(advertised.system).toEndWith("turns is any whole number from 5 to 200.");
  const legacy = await bodyFor(undefined);
  expect(legacy.turns).toEqual([5, 10, 30]);
  expect(legacy.system).not.toContain("Answer with");
});

test("rejects a malformed lease-protocol advertisement", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json({
        object: "list",
        data: [{ id: policyModel, lease_protocol: [5, 10, 30] }],
      });
    }
    throw new Error("unexpected request");
  }) as typeof fetch;

  const selection = selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"),
    selectorBackend,
  });
  await expect(selection).rejects.toMatchObject({
    status: 502,
    code: "selector_invalid_response",
  });
});

test("rejects a bare action completion when a lease was required", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement(true));
    }
    return Response.json(policyResponse('{"action":"A"}'));
  }) as unknown as typeof fetch;

  const selection = selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    selectorBackend,
  });
  await expect(selection).rejects.toMatchObject({
    status: 502,
    code: "selector_invalid_response",
  });
});

test("rejects invalid GRPO policy actions", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    return Response.json(policyResponse('{"action":"Z"}', 1));
  }) as unknown as typeof fetch;

  const selection = selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    selectorBackend,
  });
  await expect(selection).rejects.toMatchObject({
    message: "GRPO policy returned an invalid response.",
    status: 502,
    code: "selector_invalid_response",
  });
});

test("decodes a valid policy response without retaining token IDs", () => {
  expect(
    parseGrpoPolicyCompletion(policyResponse('{"action":"AA"}'), policyModel),
  ).toEqual({
    completion: '{"action":"AA"}',
    reasoning: undefined,
    model: policyModel,
    hfAdapterRevision: policyRevision,
    promptTokens: 100,
    completionTokens: 3,
    thinkingTokens: 0,
    inferenceLatencyMs: 125.5,
  });
});

test("carries the thinking trace when serving exposes reasoning_content", () => {
  const response = policyResponse('{"action":"A"}', 67, 64);
  (response.choices[0].message as Record<string, unknown>).reasoning_content =
    "Action A is cheapest for a simple fix.";

  expect(parseGrpoPolicyCompletion(response, policyModel)).toMatchObject({
    completion: '{"action":"A"}',
    reasoning: "Action A is cheapest for a simple fix.",
  });
});

test("rejects a non-string reasoning_content", () => {
  const response = policyResponse('{"action":"A"}');
  (response.choices[0].message as Record<string, unknown>).reasoning_content = 7;

  expect(() => parseGrpoPolicyCompletion(response, policyModel)).toThrow(
    "GRPO policy returned an invalid response.",
  );
});

test("counts a thinking segment that never reaches the message content", () => {
  // Thinking is billed as completion tokens but never reaches message content,
  // which stays the bare action JSON.
  const response = policyResponse('{"action":"A"}', 67, 64);

  expect(parseGrpoPolicyCompletion(response, policyModel)).toMatchObject({
    completion: '{"action":"A"}',
    completionTokens: 67,
    thinkingTokens: 64,
  });
});

test("rejects inconsistent policy usage metadata", () => {
  const response = policyResponse('{"action":"A"}');
  response.usage.total_tokens = 102;

  expect(() => parseGrpoPolicyCompletion(response, policyModel)).toThrow(
    "GRPO policy returned an invalid response.",
  );
});

test("retries a malformed GRPO action once and retains the rejected output", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    const [action] = policyActions(body);
    return Response.json(
      policyResponse(
        completions === 1 ? '{"action":"unavailable"}' : JSON.stringify({ action }),
      ),
    );
  }) as typeof fetch;

  const run = await selectModel({
    messages: [{ role: "user", content: "hello" }],
    candidates: mediumCandidates(
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4-6",
    ),
    selectorBackend,
  });

  expect(completions).toBe(2);
  expect(run.rejectedOutputTexts).toEqual(['{"action":"unavailable"}']);
  expect(run.outputText).toMatch(/^\{"action":"[A-Z]+"\}$/);
});

test("exposes both malformed GRPO attempts in the failed selector trace", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    return Response.json(policyResponse('{"action":"unavailable"}'));
  }) as typeof fetch;

  let thrown: unknown;
  try {
    await selectModel({
      messages: [{ role: "user", content: "hello" }],
      candidates: mediumCandidates(
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-6",
      ),
      selectorBackend,
    });
  } catch (error) {
    thrown = error;
  }

  expect(completions).toBe(2);
  expect(thrown).toMatchObject({
    status: 502,
    code: "selector_invalid_response",
  });
  expect(selectorTraceFromError(thrown)).toMatchObject({
    selectorModel: "grpo-policy",
    outputText: '{"action":"unavailable"}',
    rejectedOutputTexts: ['{"action":"unavailable"}'],
  });
});

test("retries an empty GRPO completion envelope before failing", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    return Response.json(policyResponse(""));
  }) as typeof fetch;

  let thrown: unknown;
  try {
    await selectModel({
      messages: [{ role: "user", content: "hello" }],
      candidates: mediumCandidates(
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-6",
      ),
      selectorBackend,
    });
  } catch (error) {
    thrown = error;
  }

  expect(completions).toBe(2);
  expect(thrown).toMatchObject({
    status: 502,
    code: "selector_invalid_response",
  });
  const trace = selectorTraceFromError(thrown);
  expect(trace?.outputText).toContain('"content":""');
  expect(trace?.rejectedOutputTexts?.[0]).toContain('"content":""');
});

test("retries a truncated (unparseable) policy body before failing", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    // A truncated JSON body: valid enough to start parsing, incomplete enough
    // to make response.json() throw — what a vLLM event-loop crash mid-
    // generation leaves the HTTP handler with.
    const truncated = '{"object":"chat.completion","choices":[{' + '';
    return new Response(truncated, {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;

  let thrown: unknown;
  try {
    await selectModel({
      messages: [{ role: "user", content: "hello" }],
      candidates: mediumCandidates(
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-6",
      ),
      selectorBackend,
    });
  } catch (error) {
    thrown = error;
  }

  expect(completions).toBe(2);
  expect(thrown).toMatchObject({
    status: 502,
    code: "selector_invalid_response",
  });
  const trace = selectorTraceFromError(thrown);
  expect(trace?.outputText).toContain("chat.completion");
  expect(trace?.rejectedOutputTexts).toHaveLength(1);
});

test("transport error on retry preserves accumulated rejected output and usage", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    // Attempt 1: valid envelope, unparseable action (accumulates trace + usage).
    // Attempt 2: network failure (transport error that would normally drop context).
    if (completions === 1) {
      return Response.json(policyResponse('{"action":"unavailable"}'));
    }
    throw new TypeError("fetch failed");
  }) as typeof fetch;

  let thrown: unknown;
  try {
    await selectModel({
      messages: [{ role: "user", content: "hello" }],
      candidates: mediumCandidates(
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-6",
      ),
      selectorBackend,
    });
  } catch (error) {
    thrown = error;
  }

  expect(completions).toBe(2);
  // Transport error preserves its original code, not relabeled.
  expect(thrown).toMatchObject({
    status: 502,
    code: "selector_execution_failed",
  });
  // But the accumulated trace from attempt 1 is still attached.
  const trace = selectorTraceFromError(thrown);
  expect(trace?.outputText).toContain("GRPO policy request failed");
  expect(trace?.rejectedOutputTexts).toEqual(['{"action":"unavailable"}']);
  // Usage from attempt 1 (envelope parsed) is preserved.
  expect(trace?.usage).toMatchObject({
    input: 100,
    output: 3,
    completion_token_count: 3,
  });
});

test("failure trace includes accumulated usage across malformed attempts", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let completions = 0;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement());
    }
    completions += 1;
    // Both attempts: valid envelope, unparseable action.
    return Response.json(policyResponse('{"action":"unavailable"}', 5));
  }) as typeof fetch;

  let thrown: unknown;
  try {
    await selectModel({
      messages: [{ role: "user", content: "hello" }],
      candidates: mediumCandidates(
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-6",
      ),
      selectorBackend,
    });
  } catch (error) {
    thrown = error;
  }

  expect(completions).toBe(2);
  expect(thrown).toMatchObject({
    status: 502,
    code: "selector_invalid_response",
  });
  // Usage from both attempts (5 completion tokens each, 100 prompt each) is
  // accumulated in the failure trace.
  const trace = selectorTraceFromError(thrown);
  expect(trace?.usage).toMatchObject({
    input: 200,
    output: 10,
    completion_token_count: 10,
  });
});

test("shares a failed lease discovery briefly instead of re-probing", async () => {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test/",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let modelsCalls = 0;
  let endpointHealthy = false;
  globalThis.fetch = (async (input: RequestInfo | URL): Promise<Response> => {
    expect(String(input).endsWith("/models")).toBe(true);
    modelsCalls += 1;
    if (!endpointHealthy) throw new Error("connect ETIMEDOUT");
    return Response.json(modelsAdvertisement(true));
  }) as typeof fetch;

  // The runtime probes before selection and select probes again for the menu;
  // both belong to the same request and must share one failed probe.
  await expect(selectorBackend.negotiatedLeaseTurns!()).rejects.toThrow();
  await expect(selectorBackend.negotiatedLeaseTurns!()).rejects.toThrow();
  expect(modelsCalls).toBe(1);

  // A later request re-probes once the failure cache expires.
  await Bun.sleep(1_100);
  endpointHealthy = true;
  expect((await selectorBackend.negotiatedLeaseTurns!()).length).toBeGreaterThan(0);
  expect(modelsCalls).toBe(2);

  // A successful probe stays cached past the failure window: no stale timer
  // may expire it and force extra probes during recovery.
  await Bun.sleep(1_100);
  expect((await selectorBackend.negotiatedLeaseTurns!()).length).toBeGreaterThan(0);
  expect(modelsCalls).toBe(2);
});

function mediumCandidates(...models: string[]) {
  return models.map((model) => ({ model, reasoningEffort: "medium" as const }));
}

function policyActions(body: Record<string, unknown> | undefined): string[] {
  const responseFormat = body?.response_format as {
    json_schema: { schema: { properties: { action: { enum: string[] } } } };
  };
  return responseFormat.json_schema.schema.properties.action.enum;
}

function modelsAdvertisement(
  leaseProtocol = false,
  imageInput: { max_images: number } | false = false,
  cacheGroupedActions?: boolean,
  leaseTurns?: number[],
) {
  return {
    object: "list",
    data: [
      {
        id: policyModel,
        object: "model",
        created: 0,
        owned_by: "private",
        lease_protocol: leaseProtocol,
        image_input: imageInput,
        ...(cacheGroupedActions === undefined ? {} : { cache_grouped_actions: cacheGroupedActions }),
        ...(leaseTurns === undefined ? {} : { lease_turns: leaseTurns }),
      },
    ],
  };
}

const IMAGE_MESSAGES = [
  {
    role: "user",
    content: [
      { type: "text", text: "transcribe these pages" },
      { type: "image_url", image_url: { url: "<image 1>" } },
      { type: "image_url", image_url: { url: "<image 2>" } },
      { type: "image_url", image_url: { url: "<image 3>" } },
    ],
  },
];
const IMAGES = [
  { index: 1, url: "data:image/png;base64,PAGE_ONE" },
  { index: 2, url: "data:image/png;base64,PAGE_TWO" },
  { index: 3, url: "data:image/png;base64,PAGE_THREE" },
];

async function selectWithImages(
  imageInput: { max_images: number } | false,
  messages: typeof IMAGE_MESSAGES = IMAGE_MESSAGES,
): Promise<{ run: Awaited<ReturnType<typeof selectModel>>; wireBody: Record<string, unknown> }> {
  const selectorBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: policyModel,
  });
  let wireBody: Record<string, unknown> | undefined;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/models")) {
      return Response.json(modelsAdvertisement(false, imageInput));
    }
    wireBody = JSON.parse(String(init?.body));
    const actions = policyActions(wireBody);
    return Response.json(policyResponse(JSON.stringify({ action: actions[0] })));
  }) as typeof fetch;
  const run = await selectModel({
    messages,
    images: IMAGES,
    candidates: mediumCandidates("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6"),
    selectorBackend,
  });
  if (wireBody === undefined) throw new Error("policy was not called");
  return { run, wireBody };
}

test("attaches request images up to the advertised cap, keeping the trace text-only", async () => {
  const { run, wireBody } = await selectWithImages({ max_images: 2 });

  const messages = wireBody.messages as Array<{ role: string; content: unknown }>;
  const user = messages.find((message) => message.role === "user");
  expect(Array.isArray(user?.content)).toBe(true);
  const parts = user?.content as Array<Record<string, unknown>>;
  expect(parts[0]?.type).toBe("text");
  const text = String(parts[0]?.text);
  expect(text).toContain("<image 1>");
  expect(text).toContain("<image 2>");
  // The third placeholder has no picture, so it must not claim one.
  expect(text).not.toContain("<image 3>");
  expect(text).toContain("<image omitted>");
  expect(parts.slice(1)).toEqual([
    { type: "image_url", image_url: { url: "data:image/png;base64,PAGE_ONE" } },
    { type: "image_url", image_url: { url: "data:image/png;base64,PAGE_TWO" } },
  ]);
  expect(JSON.stringify(wireBody)).not.toContain("PAGE_THREE");

  const trace = JSON.stringify(run.selectorRequest);
  expect(trace).not.toContain("PAGE_ONE");
  expect(trace).toContain("<image 1>");
  expect(trace).toContain("<image omitted>");
});

test("attaches only the images whose placeholders survived compaction, relabeled in order", async () => {
  // History compaction dropped the turn carrying <image 1>; only the later
  // placeholders reach the prompt.
  const { run, wireBody } = await selectWithImages({ max_images: 4 }, [
    {
      role: "user",
      content: [
        { type: "text", text: "continue transcribing" },
        { type: "image_url", image_url: { url: "<image 3>" } },
        { type: "image_url", image_url: { url: "<image 2>" } },
      ],
    },
  ]);

  const messages = wireBody.messages as Array<{ role: string; content: unknown }>;
  const parts = messages.find((message) => message.role === "user")?.content as Array<
    Record<string, unknown>
  >;
  expect(parts.slice(1)).toEqual([
    { type: "image_url", image_url: { url: "data:image/png;base64,PAGE_THREE" } },
    { type: "image_url", image_url: { url: "data:image/png;base64,PAGE_TWO" } },
  ]);
  const text = String(parts[0]?.text);
  // Picture 1 is PAGE_THREE and Picture 2 is PAGE_TWO, so the labels follow.
  expect(text.indexOf("<image 1>")).toBeLessThan(text.indexOf("<image 2>"));
  expect(text).not.toContain("<image 3>");
  expect(JSON.stringify(wireBody)).not.toContain("PAGE_ONE");
  expect(JSON.stringify(run.selectorRequest)).not.toContain("<image 3>");
});

test("sends a text-only request when the policy does not advertise image input", async () => {
  const { wireBody } = await selectWithImages(false);

  const messages = wireBody.messages as Array<{ role: string; content: unknown }>;
  const user = messages.find((message) => message.role === "user");
  expect(typeof user?.content).toBe("string");
  expect(JSON.stringify(wireBody)).not.toContain("PAGE_ONE");
});

function policyResponse(content: string, completionTokens = 3, thinkingTokens = 0) {
  return {
    id: "chatcmpl-policy",
    object: "chat.completion",
    model: policyModel,
    choices: [
      {
        index: 0,
        message: { role: "assistant", content },
        finish_reason: "stop",
      },
    ],
    usage: {
      prompt_tokens: 100,
      completion_tokens: completionTokens,
      total_tokens: 100 + completionTokens,
    },
    x_modal: {
      hf_adapter_revision: policyRevision,
      completion_token_ids: Array.from(
        { length: completionTokens },
        (_, index) => 101 + index,
      ),
      thinking_tokens: thinkingTokens,
      inference_latency_ms: 125.5,
    },
  };
}

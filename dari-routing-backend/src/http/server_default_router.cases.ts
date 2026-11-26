import type { ReasoningEffort } from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import { createGrpoPolicySelectorBackend } from "../strategies/grpo_policy";
import {
  handleRequest,
  managedCredentials,
  postDefaultChat,
  routerFetchMock,
  testModelConfig,
  testState,
} from "./server_test_fixture";

test("standard /v1 uses the org-scoped default GRPO policy router", async () => {
  const canonicalRouterId = "rtr_default_org_1";
  const defaultModels = [
    "openai/gpt-5.6-sol",
    "zai-org/GLM-5.2",
    "fireworks/deepseek-ai/DeepSeek-V4-Flash",
  ];
  const defaultThinkingLevels = {
    "openai/gpt-5.6-sol": ["medium", "high", "xhigh"],
    "zai-org/GLM-5.2": ["high"],
    "fireworks/deepseek-ai/DeepSeek-V4-Flash": ["high"],
  } satisfies Record<string, ReasoningEffort[]>;
  testState.dariBackend = createGrpoPolicySelectorBackend({
    endpoint: "https://policy.example.test",
    bearerToken: "policy-secret",
    model: "router-grpo-fullctx150-nf4",
  });
  const backendFetch = routerFetchMock({
    expectedRouterId: "default",
    resolveBodyCheck: (body) => expect(body.api_key).toBe("dak_org_1"),
    resolveResponse: {
      router_id: canonicalRouterId,
      organization_id: "org_1",
      api_key_id: "oak_org_1",
      attributed_user_id: "usr_org_1",
      enabled_models: defaultModels,
      provider_keys: {
        fireworks: "sk-managed-fireworks",
        openai: "sk-managed-openai",
      },
      provider_key_sources: {
        fireworks: "user",
        openai: "user",
      },
      provider_credentials: managedCredentials({
        "openai/gpt-5.6-sol": "sk-managed-openai",
        "zai-org/GLM-5.2": "sk-managed-fireworks",
        "fireworks/deepseek-ai/DeepSeek-V4-Flash": "sk-managed-fireworks",
      }),
      routing_strategy: "dari",
      speculative_routing: true,
      model_thinking_levels: defaultThinkingLevels,
      model_configs: Object.fromEntries(
        defaultModels.map((model) => [
          model,
          testModelConfig(
            model,
            { input: 0.2, output: 0.4 },
            defaultThinkingLevels[model as keyof typeof defaultThinkingLevels],
          ),
        ]),
      ),
      evals: [],
    },
  });
  let policyCalls = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input) === "https://policy.example.test/models") {
      return Response.json({
        object: "list",
        data: [
          {
            id: "router-grpo-fullctx150-nf4",
            object: "model",
            created: 0,
            owned_by: "private",
            lease_protocol: false,
          },
        ],
      });
    }
    if (String(input) !== "https://policy.example.test/chat/completions") {
      return await backendFetch(input, init);
    }
    policyCalls += 1;
    expect(new Headers(init?.headers).get("authorization")).toBe(
      "Bearer policy-secret",
    );
    const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
    const actions = policyActions(body);
    return Response.json({
      id: "chatcmpl-policy",
      object: "chat.completion",
      model: "router-grpo-fullctx150-nf4",
      choices: [
        {
          index: 0,
          message: {
            role: "assistant",
            content: JSON.stringify({ action: actions[0] }),
          },
          finish_reason: "stop",
        },
      ],
      usage: { prompt_tokens: 100, completion_tokens: 1, total_tokens: 101 },
      x_modal: {
        hf_adapter_revision: "eda01bf907bdf10556d60dbaaf56062ba276319d",
        completion_token_ids: [101],
        thinking_tokens: 0,
        inference_latency_ms: 125.5,
      },
    });
  }) as typeof fetch;

  const response = await postDefaultChat(
    { model: "dari/routing", messages: [{ role: "user", content: "hello" }] },
    { Authorization: "Bearer dak_org_1" },
  );

  expect(response.status).toBe(200);
  expect(policyCalls).toBe(1);
  expect(defaultModels).toContain(
    response.headers.get("x-dari-selected-model") ?? "",
  );
  expect(testState.providerCalls).toHaveLength(1);
  expect(defaultModels).toContain(testState.providerCalls[0]?.model);
  expect(testState.ingestPayloads[0]).toMatchObject({
    organization_id: "org_1",
    router_id: canonicalRouterId,
    api_key_id: "oak_org_1",
    selector: {
      selector_model: "grpo-policy/router-grpo-fullctx150-nf4@eda01bf907bd",
    },
  });
  expect(testState.usageCalls[0]?.body).toMatchObject({
    organization_id: "org_1",
    router_id: canonicalRouterId,
  });

  const missingKey = await handleRequest(
    new Request("https://routing.test/v1/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: "dari/routing",
        messages: [{ role: "user", content: "hello" }],
      }),
    }),
  );
  expect(missingKey.status).toBe(401);
});

function policyActions(body: Record<string, unknown>): string[] {
  const responseFormat = body.response_format as {
    json_schema: { schema: { properties: { action: { enum: string[] } } } };
  };
  return responseFormat.json_schema.schema.properties.action.enum;
}

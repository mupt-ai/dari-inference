import { expect, test } from "bun:test";

import { prepareProviderExecution } from "./provider_call";
import type { ResolvedRouter } from "../types";

const mappedRouter = (overrides: Partial<ResolvedRouter> = {}): ResolvedRouter => ({
  router_id: "rtr_openrouter",
  organization_id: "org_1",
  api_key_id: "key_1",
  attributed_user_id: null,
  enabled_models: ["xai/grok-4.5"],
  provider_keys: { openrouter: "or-key" },
  provider_key_sources: { openrouter: "user" },
  billing_policy_version: "legacy",
  admitted_at: "2026-08-31T00:00:00.123456+00:00",
  model_configs: {
    "xai/grok-4.5": {
      provider: "openrouter",
      native_model_id: "x-ai/grok-4.5",
      api: "openai-completions",
      cost: { input: 2, output: 6, cached_input: 0.3, cache_write: 0 },
    },
  },
  ...overrides,
});

const prepare = (credentials: ResolvedRouter) =>
  prepareProviderExecution({
    decision: {
      selectedModel: "xai/grok-4.5",
      reasoningEffort: "high",
      reason: "test",
    },
    credentials,
    billable: true,
    routerId: credentials.router_id,
    pricing: () => null,
    conversationId: "conv_1",
    reportLegacyManagedUsage: true,
  });

test("prepareProviderExecution uses the mapped provider key and keeps BYOK unbilled", () => {
  const execution = prepare(mappedRouter());
  expect(execution.apiKey).toBe("or-key");
  expect(execution.headers["X-Dari-Provider-Key-Source"]).toBe("user");
  expect(execution.usageContext).toBeUndefined();
});

test("prepareProviderExecution stamps legacy managed usage and suppresses it for savings", () => {
  const managed = mappedRouter({
    provider_keys: { openrouter: "managed-key" },
    provider_key_sources: { openrouter: "managed" },
  });

  const legacy = prepare(managed);
  expect(legacy.usageContext?.billingPolicyVersion).toBe("legacy");
  expect(legacy.usageContext?.admittedAt).toBe(
    "2026-08-31T00:00:00.123456+00:00",
  );

  const savings = prepareProviderExecution({
    decision: {
      selectedModel: "xai/grok-4.5",
      reasoningEffort: "high",
      reason: "test",
    },
    credentials: {
      ...managed,
      billing_policy_version: "savings_v1",
    },
    billable: true,
    routerId: managed.router_id,
    pricing: () => null,
    conversationId: "conv_1",
    reportLegacyManagedUsage: false,
  });
  expect(savings.usageContext).toBeUndefined();
});

test("prepareProviderExecution carries Bedrock SigV4 credentials without exposing them as an API key", () => {
  const execution = prepareProviderExecution({
    decision: {
      selectedModel: "openai/gpt-5.6-sol",
      reasoningEffort: "medium",
      reason: "test",
    },
    credentials: mappedRouter({
      enabled_models: ["openai/gpt-5.6-sol"],
      provider_keys: {},
      provider_auth: {
        "amazon-bedrock": {
          type: "aws_sigv4",
          access_key_id: "AKIAEXAMPLE",
          secret_access_key: "secret-example",
          session_token: "session-example",
          region: "us-east-1",
        },
      },
      provider_key_sources: { "amazon-bedrock": "user" },
      model_configs: {
        "openai/gpt-5.6-sol": {
          provider: "amazon-bedrock",
          native_model_id: "global.openai.gpt-5.6-sol",
          api: "bedrock-converse-stream",
          cost: { input: 1, output: 2 },
        },
      },
    }),
    billable: true,
    routerId: "rtr_openrouter",
    pricing: () => null,
    conversationId: "conv_1",
    reportLegacyManagedUsage: true,
  });

  expect(execution.apiKey).toBe("");
  expect(execution.auth).toEqual({
    type: "aws_sigv4",
    access_key_id: "AKIAEXAMPLE",
    secret_access_key: "secret-example",
    session_token: "session-example",
    region: "us-east-1",
  });
  expect(execution.headers["X-Dari-Provider-Key-Source"]).toBe("user");
});

test("prepareProviderExecution injects strict OpenRouter controls only for ZDR OpenRouter", () => {
  const zdr = prepare(mappedRouter({ zdr: true }));
  expect(zdr.config?.openrouter_routing).toEqual({
    data_collection: "deny",
    zdr: true,
  });

  const retained = prepare(mappedRouter({ zdr: false }));
  expect(retained.config?.openrouter_routing).toBeUndefined();

  const xai = mappedRouter({
    zdr: true,
    provider_keys: { xai: "xai-key" },
    provider_key_sources: { xai: "user" },
    model_configs: {
      "xai/grok-4.5": {
        provider: "xai",
        native_model_id: "grok-4.5",
        api: "openai-responses",
        cost: { input: 2, output: 6, cached_input: 0.3, cache_write: 0 },
      },
    },
  });
  expect(prepare(xai).config?.openrouter_routing).toBeUndefined();
});

import { expect, test } from "bun:test";

import { prepareProviderExecution } from "./execution";
import type { ResolvedRouter } from "../types";

const mappedRouter = (overrides: Partial<ResolvedRouter> = {}): ResolvedRouter => ({
  router_id: "rtr_openrouter",
  organization_id: "org_1",
  api_key_id: "key_1",
  attributed_user_id: null,
  enabled_models: ["xai/grok-4.5"],
  provider_keys: { openrouter: "or-key" },
  provider_key_sources: { openrouter: "user" },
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
  });

test("prepareProviderExecution uses the mapped provider key and keeps BYOK unbilled", () => {
  const execution = prepare(mappedRouter());
  expect(execution.apiKey).toBe("or-key");
  expect(execution.headers["X-Dari-Provider-Key-Source"]).toBe("user");
  expect(execution.usageContext).toBeUndefined();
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

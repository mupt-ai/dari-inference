import { expect, test } from "bun:test";

import { providerKeyForSelectedModel } from "./routing";

test("requires a stored provider key for the selected model", () => {
  expect(
    providerKeyForSelectedModel({
      selectedModel: "deepseek-ai/DeepSeek-V4-Pro-0813",
      credentials: credentials(
        "deepseek-ai/DeepSeek-V4-Pro-0813",
        { fireworks: " sk-fireworks " },
        { fireworks: "managed" },
      ),
    }),
  ).toBe("sk-fireworks");
  expect(
    providerKeyForSelectedModel({
      selectedModel: "zai-org/GLM-5.2",
      credentials: credentials(
        "zai-org/GLM-5.2",
        { fireworks: " sk-fireworks " },
        { fireworks: "managed" },
      ),
    }),
  ).toBe("sk-fireworks");
  expect(() =>
    providerKeyForSelectedModel({
      selectedModel: "anthropic/claude-sonnet-4-6",
      credentials: credentials(
        "anthropic/claude-sonnet-4-6",
        { openai: "sk-openai" },
      ),
    }),
  ).toThrow("No stored Anthropic provider key is configured for this router.");
  expect(() =>
    providerKeyForSelectedModel({
      selectedModel: "openai/gpt-4.1-mini",
      credentials: credentials(
        "openai/gpt-4.1-mini",
        {},
        { openai: "managed" },
      ),
    }),
  ).toThrow("No Dari-managed OpenAI provider key is configured for this router.");
});

function credentials(
  model: string,
  providerKeys: Record<string, string>,
  providerKeySources?: Record<string, "managed" | "user">,
) {
  return {
    router_id: "rtr_1",
    organization_id: "org_1",
    api_key_id: null,
    attributed_user_id: null,
    enabled_models: [model],
    provider_keys: providerKeys,
    model_configs: {
      [model]: {
        provider: model === "zai-org/GLM-5.2" || model.startsWith("deepseek-ai/")
          ? "fireworks"
          : model.slice(0, model.indexOf("/")),
        native_model_id: model,
        api: "openai-completions",
        cost: { input: 0, output: 0 },
      },
    },
    ...(providerKeySources === undefined
      ? {}
      : { provider_key_sources: providerKeySources }),
  };
}

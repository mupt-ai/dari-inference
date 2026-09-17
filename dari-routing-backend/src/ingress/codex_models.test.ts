import { expect, test } from "bun:test";
import { codexModelsResponse } from "./codex_models";
import type { ResolvedRouterModelConfig } from "../types";

const config: ResolvedRouterModelConfig = {
  provider: "openai", native_model_id: "test", api: "openai-responses",
  context_window: 1_050_000, standard_context_limit: 272_000,
  cost: { input: 1, output: 2 },
};

test("Codex advertises the largest usable candidate window", () => {
  const response = codexModelsResponse({
    enabled_models: ["bounded", "uncapped"],
    model_configs: {
      bounded: config,
      uncapped: { ...config, context_window: 1_000_000, standard_context_limit: null },
    },
  }, false);
  expect((response.models as Array<Record<string, unknown>>)[0]!.context_window).toBe(1_000_000);
});

test("a bounded-only Codex router stays in its standard-price range", () => {
  const response = codexModelsResponse({ enabled_models: ["bounded"], model_configs: { bounded: config } }, false);
  expect((response.models as Array<Record<string, unknown>>)[0]!.context_window).toBe(272_000);
});

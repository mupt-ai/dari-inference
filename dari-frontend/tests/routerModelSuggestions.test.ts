import { expect, test } from "bun:test";

import type { RouterModelGroup, RouterModelSuggestion } from "../src/lib/auth";
import { applyModelSuggestion } from "../src/lib/routerModelSuggestions";

const groups: RouterModelGroup[] = [
  {
    provider: "anthropic",
    provider_label: "Anthropic",
    models: [
      model("anthropic/claude-fable-5-1", "Fable", {
        default_thinking_level: "medium",
        supported_thinking_levels: ["medium", "high"],
      }),
      model("anthropic/claude-opus-5"),
      model("anthropic/claude-fable-5", true),
    ],
  },
  {
    provider: "openai",
    provider_label: "OpenAI",
    models: [model("openai/gpt-5.6-sol")],
  },
  {
    provider: "fireworks",
    provider_label: "Fireworks",
    models: [model("zai-org/GLM-5.3-Flash")],
  },
];

const suggestions: RouterModelSuggestion[] = [
  {
    id: "claude",
    label: "Claude Code",
    description: "Claude Fable 5.1, GLM 5.3 Flash, Grok 4.7, and GPT-5.6 Sol.",
    model_ids: [
      "anthropic/claude-fable-5-1",
      "zai-org/GLM-5.3-Flash",
      "xai/grok-4.7",
      "openai/gpt-5.6-sol",
    ],
    models: {
      "anthropic/claude-fable-5-1": ["high"],
      "zai-org/GLM-5.3-Flash": ["high"],
      "xai/grok-4.7": ["high"],
      "openai/gpt-5.6-sol": ["medium"],
    },
    eval_ids: ["evl_public_vals_terminal_bench_2_1"],
  },
  {
    id: "codex",
    label: "Codex",
    description: "GPT-5.6 Sol, Terra, and Luna.",
    model_ids: [
      "openai/gpt-5.6-sol",
      "openai/gpt-5.6-terra",
      "openai/gpt-5.6-luna",
    ],
    models: {
      "openai/gpt-5.6-sol": ["medium", "xhigh"],
      "openai/gpt-5.6-terra": ["medium"],
      "openai/gpt-5.6-luna": ["medium"],
    },
    eval_ids: [],
  },
];

test("applying a suggestion selects only available non-deprecated models", () => {
  const result = applyModelSuggestion(
    suggestions.find((suggestion) => suggestion.id === "claude")!,
    groups,
  );

  expect(Object.keys(result.modelThinkingLevels)).toEqual([
    "anthropic/claude-fable-5-1",
    "zai-org/GLM-5.3-Flash",
    "openai/gpt-5.6-sol",
  ]);
  expect(result.modelProviders).toEqual({
    "anthropic/claude-fable-5-1": "anthropic",
    "zai-org/GLM-5.3-Flash": "zai-org",
    "openai/gpt-5.6-sol": "openai",
  });
});

test("applying a suggestion selects only models present in the catalog", () => {
  const suggestion = suggestions.find((item) => item.id === "codex")!;
  const result = applyModelSuggestion(suggestion, groups);

  expect(Object.keys(result.modelThinkingLevels)).toEqual([
    "openai/gpt-5.6-sol",
  ]);
});

function model(
  id: string,
  deprecated = false,
  overrides: Partial<RouterModelGroup["models"][number]> = {},
): RouterModelGroup["models"][number] {
  return {
    id,
    provider: id.split("/")[0],
    display_name: id,
    cost: { input: 1, output: 2 },
    deprecated,
    ...overrides,
  };
}

// Exercise the deploy-owned presets rather than maintaining another copy of
// their model lists in frontend fixtures.
import presetConfig from "../../dari-backend/config/router-model-suggestions.json";

test("every shared preset applies its exact models and reasoning levels", () => {
  expect(presetConfig.suggestions.map((item) => item.id).sort()).toEqual([
    "claude", "codex", "default",
  ]);
  for (const preset of presetConfig.suggestions) {
    const catalog: RouterModelGroup[] = [{
      provider: "managed",
      provider_label: "Managed",
      models: Object.entries(preset.models).map(([id, levels]) => model(id, false, {
        supported_thinking_levels: levels,
        default_thinking_level: levels[0],
      })),
    }];
    const result = applyModelSuggestion(
      { ...preset, model_ids: Object.keys(preset.models) },
      catalog,
    );
    expect(result.modelThinkingLevels).toEqual(preset.models);
  }
});

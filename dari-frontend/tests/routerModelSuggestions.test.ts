import { expect, test } from "bun:test";

import type { RouterModelGroup } from "../src/lib/auth";
import {
  applyModelSuggestion,
  ROUTER_MODEL_SUGGESTIONS,
} from "../src/lib/routerModelSuggestions";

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

test("suggestions order General, Codex, and Claude Code", () => {
  expect(ROUTER_MODEL_SUGGESTIONS.map((item) => item.label)).toEqual([
    "General",
    "Codex",
    "Claude Code",
  ]);
});

test("applying a suggestion selects only available non-deprecated models", () => {
  const result = applyModelSuggestion(
    ROUTER_MODEL_SUGGESTIONS.find(
      (suggestion) => suggestion.id === "claude-code",
    )!,
    groups,
  );

  expect(Object.keys(result.modelThinkingLevels)).toEqual([
    "anthropic/claude-fable-5-1",
    "anthropic/claude-opus-5",
    "zai-org/GLM-5.3-Flash",
  ]);
  expect(result.modelProviders).toEqual({
    "anthropic/claude-fable-5-1": "anthropic",
    "anthropic/claude-opus-5": "anthropic",
    "zai-org/GLM-5.3-Flash": "zai-org",
  });
});

test("applying a suggestion selects only models present in the catalog", () => {
  const suggestion = ROUTER_MODEL_SUGGESTIONS.find(
    (item) => item.id === "codex",
  )!;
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

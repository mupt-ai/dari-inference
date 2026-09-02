import { expect, test } from "bun:test";

import type { RouterModelGroup } from "../src/lib/auth";
import {
  addCanonicalModels,
  canonicalModelRows,
  deselectCanonicalModel,
  selectableCanonicalModelRows,
  selectModelProvider,
} from "../src/lib/routerModelProviderSelection";

const groups: RouterModelGroup[] = [
  {
    provider: "openai",
    provider_label: "OpenAI",
    models: [{
      id: "openai/gpt-test",
      provider: "openai",
      display_name: "GPT Test",
      supported_thinking_levels: ["off", "high"],
      supports_fast_mode: true,
      context_window: 200_000,
      cost: { input: 1, output: 2 },
    }],
  },
  {
    provider: "openrouter",
    provider_label: "OpenRouter",
    models: [
      {
        id: "openai/gpt-test",
        provider: "openrouter",
        display_name: "GPT Test",
        supported_thinking_levels: ["high"],
        default_thinking_level: "high",
        supports_fast_mode: false,
        context_window: 100_000,
        cost: { input: 3, output: 4 },
      },
      {
        id: "anthropic/claude-test",
        provider: "openrouter",
        display_name: "Claude Test",
        supported_thinking_levels: ["high"],
        cost: { input: 5, output: 6 },
      },
    ],
  },
  {
    provider: "meta",
    provider_label: "Meta",
    models: [{
      id: "meta/muse-test",
      provider: "meta",
      display_name: "Muse Test",
      supported_thinking_levels: ["medium"],
      cost: { input: 1, output: 1 },
    }],
  },
];

const rows = canonicalModelRows(groups);

test("catalog rows are canonical model-first with provider offerings", () => {
  expect(rows.map((row) => row.id)).toEqual([
    "anthropic/claude-test",
    "openai/gpt-test",
    "meta/muse-test",
  ]);
  expect(rows.find((row) => row.id === "openai/gpt-test")?.offerings.map((item) => item.model.provider)).toEqual([
    "openai",
    "openrouter",
  ]);
});

test("deprecated models remain in the catalog but cannot be newly selected", () => {
  const deprecatedRows = canonicalModelRows([
    {
      provider: "anthropic",
      provider_label: "Anthropic",
      models: [
        {
          id: "anthropic/claude-fable-5",
          provider: "anthropic",
          display_name: "Claude Fable 5",
          deprecated: true,
          cost: { input: 1, output: 2 },
        },
        {
          id: "anthropic/claude-fable-5-1",
          provider: "anthropic",
          display_name: "Claude Fable 5.1",
          cost: { input: 1, output: 2 },
        },
      ],
    },
  ]);

  expect(deprecatedRows.map((row) => row.id)).toContain(
    "anthropic/claude-fable-5",
  );
  expect(selectableCanonicalModelRows(deprecatedRows).map((row) => row.id)).toEqual([
    "anthropic/claude-fable-5-1",
  ]);
});

test("owner-namespace models select the catalog default provider", () => {
  const ownerNamespaceRows = canonicalModelRows([
    {
      provider: "openrouter",
      provider_label: "A OpenRouter",
      models: [{
        id: "zai-org/GLM-5.2",
        provider: "openrouter",
        default_provider: "fireworks",
        display_name: "GLM-5.2",
        supported_thinking_levels: ["max"],
        cost: { input: 1, output: 2 },
      }],
    },
    {
      provider: "fireworks",
      provider_label: "Z Fireworks",
      models: [{
        id: "zai-org/GLM-5.2",
        provider: "fireworks",
        default_provider: "fireworks",
        display_name: "GLM-5.2",
        supported_thinking_levels: ["max"],
        cost: { input: 1, output: 2 },
      }],
    },
  ]);

  expect(ownerNamespaceRows[0]?.offerings[0]?.model.provider).toBe(
    "fireworks",
  );
  expect(
    addCanonicalModels(
      { modelProviders: {}, modelThinkingLevels: {}, fastModels: [] },
      ownerNamespaceRows,
      ["zai-org/GLM-5.2"],
    ).modelProviders,
  ).toEqual({ "zai-org/GLM-5.2": "fireworks" });
});

test("adding models selects their native or default offering", () => {
  const result = addCanonicalModels({
    modelProviders: {},
    modelThinkingLevels: {},
    fastModels: [],
  }, rows, ["openai/gpt-test", "anthropic/claude-test"]);
  expect(result.added).toBe(2);
  expect(result.modelProviders).toEqual({
    "openai/gpt-test": "openai",
    "anthropic/claude-test": "openrouter",
  });
  expect(result.modelThinkingLevels).toEqual({
    "openai/gpt-test": ["off"],
    "anthropic/claude-test": ["high"],
  });
});

test("adding models leaves an already-selected model unchanged", () => {
  const result = addCanonicalModels({
    modelProviders: { "openai/gpt-test": "openrouter" },
    modelThinkingLevels: { "openai/gpt-test": ["high"] },
    fastModels: [],
  }, rows, ["openai/gpt-test"]);
  expect(result.added).toBe(0);
  expect(result.modelProviders["openai/gpt-test"]).toBe("openrouter");
});

test("provider switch reconciles thinking and Fast Mode state", () => {
  const row = rows.find((item) => item.id === "openai/gpt-test")!;
  const switched = selectModelProvider({
    modelProviders: { [row.id]: "openai" },
    modelThinkingLevels: { [row.id]: ["off", "high"] },
    fastModels: [row.id],
  }, row, "openrouter");
  expect(switched.modelProviders[row.id]).toBe("openrouter");
  expect(switched.modelThinkingLevels[row.id]).toEqual(["high"]);
  expect(switched.fastModels).toEqual([]);
});

test("provider switch repairs an unavailable saved provider binding", () => {
  const row = rows.find((item) => item.id === "openai/gpt-test")!;
  const repaired = selectModelProvider({
    modelProviders: { [row.id]: "removed-provider" },
    modelThinkingLevels: { [row.id]: ["high"] },
    fastModels: [],
  }, row, "openai");
  expect(repaired.modelProviders[row.id]).toBe("openai");
  expect(repaired.modelThinkingLevels[row.id]).toEqual(["high"]);
});

test("deselect removes stale model provider and related state", () => {
  const deselected = deselectCanonicalModel({
    modelProviders: { "openai/gpt-test": "openrouter" },
    modelThinkingLevels: { "openai/gpt-test": ["high"] },
    fastModels: ["openai/gpt-test"],
  }, "openai/gpt-test");
  expect(deselected).toEqual({
    modelProviders: {},
    modelThinkingLevels: {},
    fastModels: [],
  });
});




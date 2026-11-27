import { expect, test } from "bun:test";

import type { EvalSummary, RouterModel } from "../src/lib/auth";
import {
  buildEvalFilterModelGroups,
  evalMatchesModelFilter,
  parseEvalModelFilter,
  withEvalModelFilter,
} from "../src/lib/evalModelFilter";

const FABLE = "anthropic/claude-fable-5";
const SOL = "openai/gpt-5.6-sol";

function evalSummary(id: string, models: EvalSummary["models"]): EvalSummary {
  return {
    id,
    name: id,
    description: null,
    min_score: 0,
    max_score: 100,
    source_url: null,
    source_name: null,
    organization_id: "org_123",
    created_by_user_id: null,
    row_count: models.length,
    models,
    picks: [],
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
    deleted_at: null,
  };
}

test("matches every selected model at any of its selected levels", () => {
  const fableMedium = evalSummary("evl_medium", [
    { model_id: FABLE, thinking_levels: ["medium"] },
    { model_id: SOL, thinking_levels: [] },
  ]);
  const fableUnleveled = evalSummary("evl_unleveled", [
    { model_id: FABLE, thinking_levels: [] },
  ]);

  expect(evalMatchesModelFilter(fableMedium, {})).toBe(true);
  expect(evalMatchesModelFilter(fableUnleveled, { [FABLE]: [] })).toBe(true);
  expect(
    evalMatchesModelFilter(fableMedium, { [FABLE]: ["medium", "high"] }),
  ).toBe(true);
  expect(evalMatchesModelFilter(fableMedium, { [FABLE]: ["high"] })).toBe(false);
  expect(
    evalMatchesModelFilter(fableUnleveled, { [FABLE]: ["medium", "high"] }),
  ).toBe(false);
  expect(evalMatchesModelFilter(fableMedium, { [FABLE]: [], [SOL]: [] })).toBe(
    true,
  );
  expect(
    evalMatchesModelFilter(fableUnleveled, { [FABLE]: [], [SOL]: [] }),
  ).toBe(false);
});

test("groups scored models into Your Models, providers, then the rest", () => {
  const groups = buildEvalFilterModelGroups(
    [
      evalSummary("evl_1", [
        { model_id: SOL, thinking_levels: ["xhigh"] },
        { model_id: FABLE, thinking_levels: ["high"] },
        { model_id: "acme/house-model", thinking_levels: [] },
        { model_id: "unprefixed", thinking_levels: [] },
      ]),
      evalSummary("evl_2", [{ model_id: FABLE, thinking_levels: ["medium"] }]),
    ],
    [
      catalogModel(FABLE, "Anthropic"),
      catalogModel("zai-org/GLM-5.3", "Z.ai"),
      { ...catalogModel("acme/house-model", "Acme"), custom: true },
    ],
  );

  // A prefix the catalog has no model for is named by the prefix itself.
  expect(groups.map((group) => group.label)).toEqual([
    "Your Models",
    "Anthropic",
    "openai",
    "Other Models",
  ]);
  expect(groups[0].models[0].label).toBe("acme/house-model");
  expect(groups[1].models).toEqual([
    {
      id: FABLE,
      label: "claude-fable-5",
      thinkingLevels: ["medium", "high"],
      evalCount: 2,
    },
  ]);
});

test("round-trips the filter through the API's model query format", () => {
  const params = withEvalModelFilter(
    new URLSearchParams("tab=public&model=stale"),
    { [FABLE]: ["medium", "high"], "ollama/llama3:8b": [] },
  );

  expect(params.get("tab")).toBe("public");
  expect(params.getAll("model")).toEqual([
    `${FABLE}:medium,high`,
    "ollama/llama3:8b",
  ]);
  expect(parseEvalModelFilter(params)).toEqual({
    [FABLE]: ["medium", "high"],
    "ollama/llama3:8b": [],
  });
});

function catalogModel(id: string, maker: string): RouterModel {
  return {
    id,
    maker,
    provider: id.split("/", 1)[0],
    display_name: id,
    cost: { input: 0, output: 0 },
  };
}

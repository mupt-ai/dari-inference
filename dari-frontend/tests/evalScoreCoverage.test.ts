import { expect, test } from "bun:test";

import { missingEvalScoreCoverage } from "../src/lib/evalScoreCoverage";

test("reports missing models and enabled thinking levels", () => {
  expect(
    missingEvalScoreCoverage(
      ["evl_reasoning"],
      {
        evl_reasoning: [
          { modelId: "openai/gpt-5.5", thinkingLevel: "high" },
          { modelId: "anthropic/claude-sonnet", thinkingLevel: null },
        ],
      },
      {
        "openai/gpt-5.5": ["low", "high"],
        "anthropic/claude-sonnet": ["off", "high"],
        "fireworks/qwen-coder": ["medium"],
      },
    ),
  ).toEqual([
    {
      evalId: "evl_reasoning",
      models: [
        {
          modelId: "openai/gpt-5.5",
          modelHasScores: true,
          thinkingLevels: ["low"],
        },
        {
          modelId: "fireworks/qwen-coder",
          modelHasScores: false,
          thinkingLevels: ["medium"],
        },
      ],
    },
  ]);
});

test("treats a generic score as covering every thinking level", () => {
  expect(
    missingEvalScoreCoverage(
      ["evl_generic"],
      {
        evl_generic: [
          { modelId: "openai/gpt-5.5", thinkingLevel: null },
        ],
      },
      {
        "openai/gpt-5.5": ["off", "low", "medium", "high"],
      },
    ),
  ).toEqual([]);
});

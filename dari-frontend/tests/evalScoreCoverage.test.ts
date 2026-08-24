import { expect, test } from "bun:test";

import {
  imputationCalibrationEvalIds,
  missingEvalScoreCoverage,
  resolveEvalScore,
} from "../src/lib/evalScoreCoverage";

test("calibrates from selected evals and every public reference eval", () => {
  const evals = [
    { id: "selected-private", organization_id: "org_1" },
    { id: "unselected-private", organization_id: "org_1" },
    { id: "selected-public", organization_id: null },
    { id: "unselected-public", organization_id: null },
  ];

  expect(
    imputationCalibrationEvalIds(
      evals,
      new Set(["selected-private", "selected-public"]),
    ),
  ).toEqual(["selected-private", "selected-public", "unselected-public"]);
});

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
          imputableThinkingLevels: [],
          knownLevels: ["high"],
        },
        {
          modelId: "fireworks/qwen-coder",
          modelHasScores: false,
          thinkingLevels: ["medium"],
          imputableThinkingLevels: [],
          knownLevels: [],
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

test("impute recognizes levels supported by cross-model pairwise ratios", () => {
  expect(
    missingEvalScoreCoverage(
      ["evl_reasoning"],
      {
        evl_reasoning: [
          { modelId: "openai/gpt-5.5", thinkingLevel: "low", score: 40 },
          { modelId: "other/model", thinkingLevel: "low", score: 20 },
          { modelId: "other/model", thinkingLevel: "medium", score: 40 },
        ],
      },
      {
        "openai/gpt-5.5": ["low", "medium", "high"],
      },
      {
        impute: true,
        scoreRanges: { evl_reasoning: { minScore: 0, maxScore: 100 } },
      },
    ),
  ).toEqual([
    {
      evalId: "evl_reasoning",
      models: [
        {
          modelId: "openai/gpt-5.5",
          modelHasScores: true,
          thinkingLevels: ["high"],
          imputableThinkingLevels: ["medium"],
          knownLevels: ["low"],
        },
      ],
    },
  ]);
});

test("impute off leaves every missing level as still-missing", () => {
  expect(
    missingEvalScoreCoverage(
      ["evl_reasoning"],
      {
        evl_reasoning: [
          { modelId: "openai/gpt-5.5", thinkingLevel: "low" },
          { modelId: "openai/gpt-5.5", thinkingLevel: "high" },
        ],
      },
      {
        "openai/gpt-5.5": ["low", "medium", "high"],
      },
    ),
  ).toEqual([
    {
      evalId: "evl_reasoning",
      models: [
        {
          modelId: "openai/gpt-5.5",
          modelHasScores: true,
          thinkingLevels: ["medium"],
          imputableThinkingLevels: [],
          knownLevels: ["low", "high"],
        },
      ],
    },
  ]);
});

test("resolves exact and generic score values before imputation", () => {
  const rows = [
    { modelId: "openai/gpt-5.5", thinkingLevel: "high" as const, score: 84 },
    { modelId: "anthropic/claude-sonnet", thinkingLevel: null, score: 91 },
  ];

  expect(resolveEvalScore(rows, "openai/gpt-5.5", "high")).toEqual({
    score: 84,
    imputed: false,
  });
  expect(resolveEvalScore(rows, "anthropic/claude-sonnet", "low")).toEqual({
    score: 91,
    imputed: false,
  });
});

test("imputes using pairwise ratios on a negative score scale", () => {
  const rows = [
    { modelId: "openai/gpt-5.5", thinkingLevel: "low" as const, score: -20 },
    { modelId: "other/a", thinkingLevel: "low" as const, score: -60 },
    { modelId: "other/a", thinkingLevel: "medium" as const, score: -20 },
    { modelId: "other/b", thinkingLevel: "low" as const, score: 0 },
    { modelId: "other/b", thinkingLevel: "medium" as const, score: 50 },
  ];

  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "medium", {
      impute: true,
      minScore: -100,
      maxScore: 100,
    }),
  ).toEqual({ score: 40, imputed: true });
  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "high", {
      impute: true,
      minScore: -100,
      maxScore: 100,
    }),
  ).toBeNull();
});

test("leaves an out-of-range ratio estimate missing instead of clamping it", () => {
  const rows = [
    { modelId: "openai/gpt-5.5", thinkingLevel: "low" as const, score: 40 },
    { modelId: "other/a", thinkingLevel: "low" as const, score: 20 },
    { modelId: "other/a", thinkingLevel: "medium" as const, score: 60 },
  ];

  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "medium", {
      impute: true,
      minScore: 0,
      maxScore: 100,
    }),
  ).toBeNull();
});

test("does not impute from an anchor at the score range floor", () => {
  const rows = [
    { modelId: "openai/gpt-5.5", thinkingLevel: "low" as const, score: 0 },
    { modelId: "other/a", thinkingLevel: "low" as const, score: 20 },
    { modelId: "other/a", thinkingLevel: "medium" as const, score: 40 },
  ];

  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "medium", {
      impute: true,
      minScore: 0,
      maxScore: 100,
    }),
  ).toBeNull();
});

test("generic Any score still covers everything even with impute on", () => {
  expect(
    missingEvalScoreCoverage(
      ["evl_generic"],
      {
        evl_generic: [{ modelId: "openai/gpt-5.5", thinkingLevel: null }],
      },
      { "openai/gpt-5.5": ["off", "low", "medium", "high"] },
      { impute: true },
    ),
  ).toEqual([]);
});

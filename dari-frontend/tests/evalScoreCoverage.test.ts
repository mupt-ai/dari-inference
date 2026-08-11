import { expect, test } from "bun:test";

import {
  missingEvalScoreCoverage,
  resolveEvalScore,
} from "../src/lib/evalScoreCoverage";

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

test("impute splits levels into interpolable vs still-missing", () => {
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
        "openai/gpt-5.5": ["off", "low", "medium", "high", "max"],
      },
      { impute: true },
    ),
  ).toEqual([
    {
      evalId: "evl_reasoning",
      models: [
        {
          modelId: "openai/gpt-5.5",
          modelHasScores: true,
          thinkingLevels: ["off", "max"],
          imputableThinkingLevels: ["medium"],
          knownLevels: ["low", "high"],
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

test("interpolates score values using the same nearest-bracket rule as router core", () => {
  const rows = [
    { modelId: "openai/gpt-5.5", thinkingLevel: "low" as const, score: 40 },
    { modelId: "openai/gpt-5.5", thinkingLevel: "high" as const, score: 70 },
    { modelId: "openai/gpt-5.5", thinkingLevel: "max" as const, score: 100 },
  ];

  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "medium", { impute: true }),
  ).toEqual({ score: 55, imputed: true });
  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "off", { impute: true }),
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

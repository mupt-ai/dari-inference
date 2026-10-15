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

test("impute recognizes levels supported by cross-model pairwise ratios", () => {
  expect(
    missingEvalScoreCoverage(
      ["evl_reasoning"],
      {
        evl_reasoning: [
          { modelId: "openai/gpt-5.5", thinkingLevel: "low", score: 40 },
          { modelId: "openai/calibrator", thinkingLevel: "low", score: 20 },
          { modelId: "openai/calibrator", thinkingLevel: "medium", score: 40 },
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

test("preview and missing coverage use only the model owner's calibration", () => {
  const rows = [
    { modelId: "openai/target", thinkingLevel: "low" as const, score: 40 },
    { modelId: "openai/calibrator", thinkingLevel: "low" as const, score: 20 },
    { modelId: "openai/calibrator", thinkingLevel: "medium" as const, score: 40 },
    { modelId: "anthropic/calibrator", thinkingLevel: "low" as const, score: 40 },
    { modelId: "anthropic/calibrator", thinkingLevel: "medium" as const, score: 20 },
    { modelId: "anthropic/calibrator", thinkingLevel: "high" as const, score: 60 },
  ];
  expect(resolveEvalScore(rows, "openai/target", "medium", {
    impute: true, minScore: 0, maxScore: 100,
  })).toEqual({ score: 80, imputed: true });
  expect(resolveEvalScore(rows, "openai/target", "high", {
    impute: true, minScore: 0, maxScore: 100,
  })).toBeNull();
  const coverage = missingEvalScoreCoverage(
    ["eval"], { eval: rows }, { "openai/target": ["low", "medium", "high"] },
    { impute: true, scoreRanges: { eval: { minScore: 0, maxScore: 100 } } },
  );
  expect(coverage[0]?.models[0]).toMatchObject({
    thinkingLevels: ["high"], imputableThinkingLevels: ["medium"],
  });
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

test("previews a predecessor score only when imputation is enabled", () => {
  const rows = [
    { modelId: "anthropic/claude-opus-5", thinkingLevel: null, score: 71 },
  ];
  expect(resolveEvalScore(rows, "anthropic/claude-opus-5-5", "high", {
    impute: true,
    minScore: 0,
    maxScore: 100,
  })).toEqual({ score: 71, imputed: true, sourceModelId: "anthropic/claude-opus-5" });
  expect(resolveEvalScore(rows, "anthropic/claude-opus-5-5", "high", {
    impute: false,
    minScore: 0,
    maxScore: 100,
  })).toBeNull();
});

test("previews GPT-6 Sol scores for GPT-6.1 Sol", () => {
  const rows = [
    { modelId: "openai/gpt-6-sol", thinkingLevel: "high" as const, score: 87 },
  ];
  expect(resolveEvalScore(rows, "openai/gpt-6.1-sol", "high", {
    impute: true,
    minScore: 0,
    maxScore: 100,
  })).toEqual({ score: 87, imputed: true, sourceModelId: "openai/gpt-6-sol" });
});

test("imputes using pairwise ratios on a negative score scale", () => {
  const rows = [
    { modelId: "openai/gpt-5.5", thinkingLevel: "low" as const, score: -20 },
    { modelId: "openai/a", thinkingLevel: "low" as const, score: -60 },
    { modelId: "openai/a", thinkingLevel: "medium" as const, score: -20 },
    { modelId: "openai/b", thinkingLevel: "low" as const, score: 0 },
    { modelId: "openai/b", thinkingLevel: "medium" as const, score: 50 },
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
    { modelId: "openai/a", thinkingLevel: "low" as const, score: 20 },
    { modelId: "openai/a", thinkingLevel: "medium" as const, score: 60 },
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
    { modelId: "openai/a", thinkingLevel: "low" as const, score: 20 },
    { modelId: "openai/a", thinkingLevel: "medium" as const, score: 40 },
  ];

  expect(
    resolveEvalScore(rows, "openai/gpt-5.5", "medium", {
      impute: true,
      minScore: 0,
      maxScore: 100,
    }),
  ).toBeNull();
});

test("preview never imputes higher effort below measured lower effort", () => {
  const rows = [
    { modelId: "openai/target", thinkingLevel: "low" as const, score: 80 },
    { modelId: "openai/calibrator", thinkingLevel: "low" as const, score: 80 },
    { modelId: "openai/calibrator", thinkingLevel: "high" as const, score: 60 },
  ];
  expect(resolveEvalScore(rows, "openai/target", "high", {
    impute: true, minScore: 0, maxScore: 100,
  })).toEqual({ score: 80, imputed: true });
  expect(resolveEvalScore(rows, "openai/calibrator", "high", {
    impute: true, minScore: 0, maxScore: 100,
  })).toEqual({ score: 60, imputed: false });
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

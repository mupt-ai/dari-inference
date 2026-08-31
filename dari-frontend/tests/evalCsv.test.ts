import { expect, test } from "bun:test";

import {
  EVAL_SCORE_MAX_ROWS,
  missingRouterModelsForScores,
  parseEvalScoreCsv,
} from "../src/lib/evalCsv";

test("parses eval score CSV rows with quoted fields and percent scores", () => {
  expect(
    parseEvalScoreCsv(
      'model_id,score,notes\n"openai/gpt-4.1-mini",87%,"fast, cheap"\n'
    )
  ).toEqual([
    { model_id: "openai/gpt-4.1-mini", score: 87, notes: "fast, cheap" },
  ]);
});

test("accepts exact eval score CSV headers with UTF-8 BOM", () => {
  expect(parseEvalScoreCsv("\uFEFFmodel_id,score\nopenai/gpt-4.1-mini,87\n")).toEqual([
    { model_id: "openai/gpt-4.1-mini", score: 87, notes: null },
  ]);
});

test("rejects non-exact eval score CSV headers", () => {
  const expected =
    "CSV header must be model_id,score with optional thinking_level and notes columns.";

  expect(() => parseEvalScoreCsv("Model ID,score\nopenai/gpt-4.1-mini,87\n")).toThrow(
    expected
  );
  expect(() =>
    parseEvalScoreCsv("model_id,score,eval_description\nopenai/gpt-4.1-mini,87,ok\n")
  ).toThrow(expected);
  expect(() =>
    parseEvalScoreCsv("model_id,score,notes,source\nopenai/gpt-4.1-mini,87,ok,manual\n")
  ).toThrow(expected);
});

test("rejects duplicate model score rows", () => {
  expect(() =>
    parseEvalScoreCsv(
      "model_id,score\nopenai/gpt-4.1-mini,87\n openai/gpt-4.1-mini ,88\n"
    )
  ).toThrow("more than one score row");
});

test("rejects malformed quoted CSV fields", () => {
  expect(() =>
    parseEvalScoreCsv('model_id,score\n"openai/gpt-4.1-mini"oops,87\n')
  ).toThrow("unexpected characters after a quoted field");

  expect(() =>
    parseEvalScoreCsv('model_id,score\nopenai/"gpt-4.1-mini",87\n')
  ).toThrow("unexpected quote in an unquoted field");
});

test("warns for router models missing from parsed score rows", () => {
  expect(
    missingRouterModelsForScores(
      parseEvalScoreCsv("model_id,score\n openai/gpt-5.5 ,91\n"),
      [
        {
          id: "openai/gpt-5.5",
          display_name: "GPT 5.5",
          supported_thinking_levels: ["low", "high"],
        },
        {
          id: "anthropic/claude-sonnet-4-6",
          display_name: "Claude Sonnet",
          supported_thinking_levels: ["low", "high"],
        },
      ]
    )
  ).toEqual([
    {
      id: "anthropic/claude-sonnet-4-6",
      displayName: "Claude Sonnet",
      thinkingLevels: ["low", "high"],
    },
  ]);
});

test("uses exact router model ids when checking missing score warnings", () => {
  expect(
    missingRouterModelsForScores([{ model_id: "gpt-5.5" }], [
      { id: "openai/gpt-5.5", display_name: "GPT 5.5" },
    ])
  ).toEqual([
    { id: "openai/gpt-5.5", displayName: "GPT 5.5", thinkingLevels: [] },
  ]);
});

test("reports exact missing thinking levels once per model", () => {
  expect(
    missingRouterModelsForScores(
      [
        {
          model_id: "openai/gpt-5.5",
          score: 91,
          thinking_level: "low",
        },
      ],
      [
        {
          id: "openai/gpt-5.5",
          display_name: "GPT 5.5",
          supported_thinking_levels: ["low", "medium"],
        },
        {
          id: "openai/gpt-5.5",
          display_name: "GPT 5.5",
          supported_thinking_levels: ["high", "medium"],
        },
      ]
    )
  ).toEqual([
    {
      id: "openai/gpt-5.5",
      displayName: "GPT 5.5",
      thinkingLevels: ["medium", "high"],
    },
  ]);
});

test("treats a generic model score as covering every thinking level", () => {
  expect(
    missingRouterModelsForScores(
      [{ model_id: "openai/gpt-5.5", score: 91 }],
      [
        {
          id: "openai/gpt-5.5",
          display_name: "GPT 5.5",
          supported_thinking_levels: ["low", "medium", "high"],
        },
      ]
    )
  ).toEqual([]);
});

test("enforces the frontend eval score row cap", () => {
  const rows = Array.from(
    { length: EVAL_SCORE_MAX_ROWS + 1 },
    (_, index) => `openai/model-${index},${index}`
  );

  expect(() => parseEvalScoreCsv(["model_id,score", ...rows].join("\n"))).toThrow(
    `at most ${EVAL_SCORE_MAX_ROWS} score rows`
  );
});

import { expect, test } from "bun:test";

import { EVAL_SCORE_MAX_ROWS, parseEvalScoreCsv } from "../src/lib/evalCsv";

test("parses eval score CSV rows with quoted fields and percent scores", () => {
  expect(
    parseEvalScoreCsv(
      'model_id,score,notes\n"openai/gpt-4.1-mini",87%,"fast, cheap"\n'
    )
  ).toEqual([
    { model_id: "openai/gpt-4.1-mini", score: 87, notes: "fast, cheap" },
  ]);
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

test("enforces the frontend eval score row cap", () => {
  const rows = Array.from(
    { length: EVAL_SCORE_MAX_ROWS + 1 },
    (_, index) => `openai/model-${index},${index}`
  );

  expect(() => parseEvalScoreCsv(["model_id,score", ...rows].join("\n"))).toThrow(
    `at most ${EVAL_SCORE_MAX_ROWS} score rows`
  );
});

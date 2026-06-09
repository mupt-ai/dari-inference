import { expect, test } from "bun:test";

import { parseEvalScoreRange } from "../src/lib/evalScoreRange";

test("parses valid eval score ranges", () => {
  expect(parseEvalScoreRange("0", "100")).toEqual({ min_score: 0, max_score: 100 });
  expect(parseEvalScoreRange(" -1.5 ", " 1.5 ")).toEqual({
    min_score: -1.5,
    max_score: 1.5,
  });
});

test("rejects blank or invalid eval score ranges", () => {
  expect(parseEvalScoreRange("", "100")).toBeNull();
  expect(parseEvalScoreRange("0", "")).toBeNull();
  expect(parseEvalScoreRange("100", "0")).toBeNull();
  expect(parseEvalScoreRange("nope", "100")).toBeNull();
});

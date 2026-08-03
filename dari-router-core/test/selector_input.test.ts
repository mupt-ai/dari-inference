import { expect, test } from "bun:test";

import { buildSelectorInput } from "../src/selector_input.js";
import type { RouterEval, RoutingCandidate } from "../src/types.js";

const CHEAP: RoutingCandidate = { model: "fireworks/cheap", reasoningEffort: "low" };
const STRONG: RoutingCandidate = { model: "fireworks/strong", reasoningEffort: "high" };

function evalCard(scores: RouterEval["scores"]): RouterEval {
  return {
    id: "evl_swe",
    name: "SWE-bench",
    description: "Coding reliability",
    min_score: 0,
    max_score: 100,
    scores,
  };
}

function scores(input: SelectorInputResult): Array<Record<string, unknown>> {
  const card = input.imported_evals[0];
  expect(card).toBeDefined();
  return card!["scores"] as Array<Record<string, unknown>>;
}

type SelectorInputResult = ReturnType<typeof buildSelectorInput>;

function selectorInput(card: RouterEval, candidates: RoutingCandidate[]): SelectorInputResult {
  return buildSelectorInput({
    candidates,
    evals: [card],
    previousDecision: null,
    costEstimates: null,
    messages: [{ role: "user", content: "Fix the failing test." }],
  });
}

test("ranks and normalizes candidate scores against the whole scorecard", () => {
  // Candidate-relative normalization would report +/-1 for these two whatever
  // the gap; the other 8 scored models are what make the numbers mean anything.
  const others = Array.from({ length: 8 }, (_, index) => ({
    model_id: `other/model-${index}`,
    score: 30 + index * 5,
  }));
  const input = selectorInput(
    evalCard([
      ...others,
      { model_id: CHEAP.model, thinking_level: "low", score: 40 },
      { model_id: STRONG.model, thinking_level: "high", score: 90 },
    ]),
    [CHEAP, STRONG],
  );

  expect(scores(input)).toEqual([
    {
      model_id: CHEAP.model,
      thinking_level: "low",
      score: 40,
      rank: 7,
      rank_total: 10,
      z_score: -0.66,
      notes: null,
    },
    {
      model_id: STRONG.model,
      thinking_level: "high",
      score: 90,
      rank: 1,
      rank_total: 10,
      z_score: 2.33,
      notes: null,
    },
  ]);
});

test("gives tied scores the same rank and a flat scorecard a zero z-score", () => {
  const input = selectorInput(
    evalCard([
      { model_id: "other/best", score: 70 },
      { model_id: CHEAP.model, thinking_level: "low", score: 50 },
      { model_id: STRONG.model, thinking_level: "high", score: 50 },
    ]),
    [CHEAP, STRONG],
  );
  expect(scores(input).map((score) => score["rank"])).toEqual([2, 2]);

  const flat = selectorInput(
    evalCard([
      { model_id: CHEAP.model, thinking_level: "low", score: 50 },
      { model_id: STRONG.model, thinking_level: "high", score: 50 },
    ]),
    [CHEAP, STRONG],
  );
  expect(scores(flat).map((score) => score["z_score"])).toEqual([0, 0]);
});

test("normalizes a thinking-level-agnostic score row against the same population", () => {
  const input = selectorInput(
    evalCard([
      { model_id: "other/weak", score: 10 },
      { model_id: "other/strong", score: 90 },
      { model_id: CHEAP.model, score: 50 },
    ]),
    [CHEAP],
  );

  expect(scores(input)[0]).toMatchObject({
    thinking_level: "low",
    score: 50,
    rank: 2,
    rank_total: 3,
    z_score: 0,
  });
});

const MID: RoutingCandidate = { model: "fireworks/mid", reasoningEffort: "medium" };

function imputedInput(
  card: RouterEval,
  candidates: RoutingCandidate[],
): SelectorInputResult {
  return buildSelectorInput({
    candidates,
    evals: [card],
    previousDecision: null,
    costEstimates: null,
    messages: [{ role: "user", content: "Fix the failing test." }],
    imputeEvalScores: true,
  });
}

test("leaves the scorecard empty when imputation is off and only other levels are scored", () => {
  const input = selectorInput(
    evalCard([
      { model_id: MID.model, thinking_level: "low", score: 40 },
      { model_id: MID.model, thinking_level: "high", score: 80 },
    ]),
    [MID],
  );
  // No exact medium and no generic Any -> no row for the candidate.
  expect(input.imported_evals).toHaveLength(0);
});

test("interpolates linearly between the two bracketing levels when imputation is on", () => {
  const input = imputedInput(
    evalCard([
      { model_id: "other/a", score: 0 },
      { model_id: "other/b", score: 100 },
      { model_id: MID.model, thinking_level: "low", score: 40 },
      { model_id: MID.model, thinking_level: "high", score: 80 },
    ]),
    [MID],
  );

  // low(40) and high(80) bracket medium; linear midpoint = 60.
  expect(scores(input)).toEqual([
    {
      model_id: MID.model,
      thinking_level: "medium",
      score: 60,
      rank: 3,
      rank_total: 4,
      z_score: 0.13,
      notes: null,
      imputed: true,
    },
  ]);
});

test("does not extrapolate from a single known level", () => {
  const input = imputedInput(
    evalCard([
      { model_id: MID.model, thinking_level: "high", score: 80 },
    ]),
    [MID],
  );
  // Only one side is known; no line to pin, so the candidate stays empty.
  expect(input.imported_evals).toHaveLength(0);
});

test("prefers an exact score over interpolation and a generic Any over interpolation", () => {
  const exactCard = evalCard([
    { model_id: MID.model, thinking_level: "medium", score: 77 },
    { model_id: MID.model, thinking_level: "low", score: 40 },
    { model_id: MID.model, thinking_level: "high", score: 80 },
  ]);
  const exactRow = scores(imputedInput(exactCard, [MID]))[0];
  expect(exactRow).toMatchObject({ score: 77 });
  expect("imputed" in exactRow).toBe(false);

  const anyCard = evalCard([
    { model_id: MID.model, score: 55 },
    { model_id: MID.model, thinking_level: "low", score: 40 },
    { model_id: MID.model, thinking_level: "high", score: 80 },
  ]);
  const anyRow = scores(imputedInput(anyCard, [MID]))[0];
  expect(anyRow).toMatchObject({ score: 55 });
  expect("imputed" in anyRow).toBe(false);
});

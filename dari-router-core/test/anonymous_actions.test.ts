import { expect, test } from "bun:test";

import type { JsonObject } from "../src/json.js";
import { ANONYMOUS_ACTION_SYSTEM_PROMPT } from "../src/prompts.js";
import {
  assignAnonymousActions,
  anonymizeSelectorInput,
  buildAnonymousPolicyPrompt,
  parseAnonymousActionSelection,
  type Rng,
} from "../src/anonymous_actions.js";

const CHEAP = "fireworks/cheap";
const STRONG = "fireworks/strong";
const MEDIUM = "openai/medium";

const CANDIDATES = [
  { model: CHEAP, reasoningEffort: "low" },
  { model: STRONG, reasoningEffort: "high" },
  { model: MEDIUM, reasoningEffort: "medium" },
];

// Deterministic multiplicative-congruential rng; the protocol only requires a
// stable [0, 1) stream.
function rng(seed: number): Rng {
  let state = seed % 2147483647;
  if (state <= 0) state += 2147483646;
  return () => {
    state = (state * 16807) % 2147483647;
    return (state - 1) / 2147483646;
  };
}

function selectorInput(): JsonObject {
  return {
    candidate_pairs: CANDIDATES.map((candidate) => ({
      model: candidate.model,
      thinking_level: candidate.reasoningEffort,
    })),
    imported_evals: [
      {
        id: "evl_swe",
        name: "SWE-bench",
        description: "Coding reliability",
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: CHEAP, thinking_level: "low", score: 40, notes: "cheap model" },
          { model_id: STRONG, thinking_level: "high", score: 90, notes: "strong model" },
          { model_id: MEDIUM, thinking_level: "medium", score: 70, notes: "medium model" },
        ],
      },
    ],
    previous_decision: {
      model: MEDIUM,
      thinking_level: "medium",
      reason: `previously selected ${MEDIUM}`,
    },
    cost_estimates: [
      { model: CHEAP, reasoning_effort: "low", pricing_known: true },
      { model: STRONG, reasoning_effort: "high", pricing_known: true },
      { model: MEDIUM, reasoning_effort: "medium", pricing_known: true },
    ],
    messages: [{ role: "user", content: "Fix the failing test." }],
  };
}

test("deterministically anonymizes every candidate-bearing selector field", () => {
  const slots = assignAnonymousActions(CANDIDATES, rng(42));
  const replay = assignAnonymousActions(CANDIDATES, rng(42));
  expect(replay).toEqual(slots);
  expect(slots.map((slot) => slot.action)).toEqual(["A", "B", "C"]);

  const anonymous = anonymizeSelectorInput(selectorInput(), slots);
  const prompt = buildAnonymousPolicyPrompt(anonymous, slots);
  const [systemMessage, userMessage] = prompt.messages;
  expect(systemMessage).toEqual({ role: "system", content: ANONYMOUS_ACTION_SYSTEM_PROMPT });
  expect(prompt.actions).toEqual(["A", "B", "C"]);

  const serialized = userMessage.content;
  const promptInput = JSON.parse(serialized) as JsonObject;
  expect(promptInput["candidate_actions"]).toEqual([
    { action: "A" },
    { action: "B" },
    { action: "C" },
  ]);
  expect(serialized).not.toContain(CHEAP);
  expect(serialized).not.toContain(STRONG);
  expect(serialized).not.toContain(MEDIUM);
  expect(serialized).not.toContain("thinking_level");
  expect(serialized).not.toContain("reasoning_effort");
  expect(serialized).not.toContain("cheap model");
  expect(serialized).toContain('"previous_action"');
  expect(serialized).toContain('"cost_estimates"');
});

test("different rng streams change the mapping but keep the candidates", () => {
  const first = assignAnonymousActions(CANDIDATES, rng(42));
  const second = assignAnonymousActions(CANDIDATES, rng(43));
  expect(
    new Set(second.map((slot) => JSON.stringify(slot.candidate))),
  ).toEqual(new Set(first.map((slot) => JSON.stringify(slot.candidate))));
});

test("resolves the strict JSON action back to the real pair", () => {
  const slots = assignAnonymousActions(CANDIDATES, rng(42));
  const selection = parseAnonymousActionSelection('{"action":"B"}', slots);

  expect(selection.action).toBe("B");
  expect(selection.candidate).toEqual(slots[1]!.candidate);
  expect(() =>
    parseAnonymousActionSelection('{"action":"B","reason":"extra"}', slots),
  ).toThrow("must contain exactly");
  expect(() => parseAnonymousActionSelection('{"action":"Z"}', slots)).toThrow(
    "unavailable action Z",
  );
});

test("supports more than 26 anonymous actions", () => {
  const candidates = Array.from({ length: 53 }, (_, index) => ({
    model: `fireworks/model-${index}`,
    reasoningEffort: "low",
  }));
  const slots = assignAnonymousActions(candidates, () => 0.999999);

  expect(slots.map((slot) => slot.action).slice(24)).toEqual([
    "Y", "Z", "AA", "AB", "AC", "AD", "AE", "AF", "AG", "AH",
    "AI", "AJ", "AK", "AL", "AM", "AN", "AO", "AP", "AQ", "AR",
    "AS", "AT", "AU", "AV", "AW", "AX", "AY", "AZ", "BA",
  ]);
});

test("rejects candidate sets that cannot form anonymous actions", () => {
  expect(() => assignAnonymousActions(CANDIDATES.slice(0, 1), rng(42))).toThrow(
    "at least two candidates",
  );
  const duplicate = [CANDIDATES[0]!, CANDIDATES[0]!];
  expect(() => assignAnonymousActions(duplicate, rng(42))).toThrow(
    "Duplicate anonymous action candidate",
  );
});

test("rejects malformed or identity-leaking selector shapes", () => {
  const slots = assignAnonymousActions(CANDIDATES, rng(42));

  const badPairs = { ...selectorInput(), candidate_pairs: null };
  expect(() => anonymizeSelectorInput(badPairs, slots)).toThrow(
    "candidate_pairs must be an array",
  );

  const mismatch = { ...selectorInput(), candidate_pairs: [] };
  expect(() => anonymizeSelectorInput(mismatch, slots)).toThrow(
    "Routing and selector candidates do not match",
  );

  const badEvals = { ...selectorInput(), imported_evals: null };
  expect(() => anonymizeSelectorInput(badEvals, slots)).toThrow(
    "imported_evals must be an array",
  );

  const badScores = { ...selectorInput(), imported_evals: [{ id: "eval", scores: null }] };
  expect(() => anonymizeSelectorInput(badScores, slots)).toThrow(
    "scores must be an array",
  );

  const badCosts = { ...selectorInput(), cost_estimates: {} };
  expect(() => anonymizeSelectorInput(badCosts, slots)).toThrow(
    "cost_estimates must be an array or null",
  );

  const staleEval = selectorInput();
  (staleEval["imported_evals"] as JsonObject[])[0]!["scores"] = [
    { model_id: "openai/not-a-candidate", thinking_level: "low", score: 1 },
  ];
  expect(() => anonymizeSelectorInput(staleEval, slots)).toThrow(
    "references unavailable candidate openai/not-a-candidate/low",
  );
});

test("rejects malformed action completions", () => {
  const slots = assignAnonymousActions(CANDIDATES, rng(42));
  expect(() => parseAnonymousActionSelection("not json", slots)).toThrow("not valid JSON");
  expect(() => parseAnonymousActionSelection('{"action":1}', slots)).toThrow(
    "action must be a string",
  );
  expect(() => parseAnonymousActionSelection("[]", slots)).toThrow("must be an object");
});

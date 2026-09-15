import { describe, expect, it } from "vitest";

import {
  ANONYMOUS_ACTION_RAW_SCORE_SYSTEM_PROMPT,
  ANONYMOUS_ACTION_SYSTEM_PROMPT,
} from "@mupt-ai/dari-router/policy-engine";

import type { ProductionRoutingState } from "../routing/productionRouting.js";
import {
  createGrpoAnonymousRoutingState,
  parseGrpoActionSelection,
} from "./actionPermutation.js";

const CHEAP = "fireworks/cheap";
const STRONG = "fireworks/strong";
const MEDIUM = "openrouter/medium";

function productionState(): ProductionRoutingState {
  const candidates = [
    { model: CHEAP, reasoningEffort: "low" },
    { model: STRONG, reasoningEffort: "high" },
    { model: MEDIUM, reasoningEffort: "medium" },
  ];
  return {
    routing: {
      candidates,
      costEstimates: [],
    },
    selectorInput: {
      candidate_pairs: candidates.map((candidate) => ({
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
            {
              model_id: CHEAP,
              thinking_level: "low",
              score: 40,
              rank: 3,
              rank_total: 3,
              z_score: -1.3,
              notes: "cheap model",
            },
            {
              model_id: STRONG,
              thinking_level: "high",
              score: 90,
              rank: 1,
              rank_total: 3,
              z_score: 1.14,
              notes: "strong model",
            },
            {
              model_id: MEDIUM,
              thinking_level: "medium",
              score: 70,
              rank: 2,
              rank_total: 3,
              z_score: 0.16,
              notes: "medium model",
            },
          ],
        },
      ],
      previous_decision: {
        model: MEDIUM,
        thinking_level: "medium",
        reason: `previously selected ${MEDIUM}`,
      },
      cost_estimates: [
        {
          model: CHEAP,
          reasoning_effort: "low",
          pricing_known: true,
          fixed_turn_cost_estimate: { projections: loopCost(0.01) },
        },
        {
          model: STRONG,
          reasoning_effort: "high",
          pricing_known: true,
          fixed_turn_cost_estimate: { projections: loopCost(0.05) },
        },
        {
          model: MEDIUM,
          reasoning_effort: "medium",
          pricing_known: true,
          fixed_turn_cost_estimate: { projections: loopCost(0.03) },
        },
      ],
      messages: [{ role: "user", content: "Fix the failing test." }],
    },
  };
}

// Loop cost at the three projected horizons, anchored on the ten-turn figure.
function loopCost(tenTurnCostUsd: number) {
  return [
    { projected_turns: 1, total_cost_usd: tenTurnCostUsd / 8 },
    { projected_turns: 10, total_cost_usd: tenTurnCostUsd },
    { projected_turns: 100, total_cost_usd: tenTurnCostUsd * 15 },
  ];
}

describe("GRPO action permutation", () => {
  it("deterministically anonymizes every candidate-bearing selector field", () => {
    const first = createGrpoAnonymousRoutingState({ state: productionState(), seed: 42 });
    const replay = createGrpoAnonymousRoutingState({ state: productionState(), seed: 42 });

    expect(replay).toEqual(first);
    expect(first.actionPermutation.slots.map((slot) => slot.action)).toEqual(["A", "B", "C"]);

    const [systemMessage, userMessage] = first.policyPrompt.messages;
    expect(systemMessage).toEqual({ role: "system", content: ANONYMOUS_ACTION_SYSTEM_PROMPT });
    expect(systemMessage.content).toContain(
      "A missing benchmark score means that action was not evaluated",
    );
    expect(first.policyPrompt.actions).toEqual(["A", "B", "C"]);

    const prompt = userMessage.content;
    expect(prompt).not.toContain(CHEAP);
    expect(prompt).not.toContain(STRONG);
    expect(prompt).not.toContain(MEDIUM);
    expect(prompt).not.toContain("thinking_level");
    expect(prompt).not.toContain("reasoning_effort");
    expect(prompt).not.toContain("cheap model");
    expect(prompt).toContain("<benchmarks>\n- SWE-bench: Coding reliability\n</benchmarks>");
    expect(prompt).toContain("## Action A");
    expect(prompt).toContain("## Action B");
    expect(prompt).toContain("## Action C");
    // Every action has loop projections here, so each block carries one cost
    // line covering the same three horizons.
    expect(prompt.match(/^- Cost: 1 turn \$.+, 10 turns \$.+, 100 turns \$.+$/gm)).toHaveLength(3);
    expect(prompt).toContain("<previous_action>");
    expect(prompt).toContain("<conversation>");
  });

  it("shows raw leaderboard scores instead of candidate standing when asked", () => {
    const standing = createGrpoAnonymousRoutingState({ state: productionState(), seed: 42 });
    const raw = createGrpoAnonymousRoutingState({
      state: productionState(),
      seed: 42,
      evalScoreFormat: "raw",
    });

    // Same seed, same letters: the format changes only what the policy reads.
    expect(raw.actionPermutation).toEqual(standing.actionPermutation);
    expect(raw.policyPrompt.messages[0]).toEqual({
      role: "system",
      content: ANONYMOUS_ACTION_RAW_SCORE_SYSTEM_PROMPT,
    });
    const prompt = raw.policyPrompt.messages[1].content;
    expect(prompt).toContain(
      "<benchmarks>\n- SWE-bench (scale 0–100, higher is better): Coding reliability\n</benchmarks>",
    );
    expect(prompt).toContain("- SWE-bench: Score 90");
    expect(prompt).toContain("- SWE-bench: Score 70");
    expect(prompt).toContain("- SWE-bench: Score 40");
    expect(prompt).not.toContain("Rank ");
    expect(prompt).not.toContain(", Z ");
    expect(prompt).not.toContain(CHEAP);
    expect(prompt).not.toContain(STRONG);
    expect(prompt).not.toContain(MEDIUM);
    expect(standing.policyPrompt.messages[1].content).not.toContain("Score ");
  });

  it("changes the mapping across seeds while retaining the same candidates", () => {
    const first = createGrpoAnonymousRoutingState({ state: productionState(), seed: 42 });
    const second = createGrpoAnonymousRoutingState({ state: productionState(), seed: 43 });

    expect(second.actionPermutation.slots).not.toEqual(first.actionPermutation.slots);
    expect(
      new Set(second.actionPermutation.slots.map((slot) => JSON.stringify(slot.candidate))),
    ).toEqual(new Set(first.actionPermutation.slots.map((slot) => JSON.stringify(slot.candidate))));
  });

  it("resolves the strict JSON action back to the real pair", () => {
    const state = createGrpoAnonymousRoutingState({ state: productionState(), seed: 42 });
    const selection = parseGrpoActionSelection('{"action":"B"}', state.actionPermutation);

    expect(selection.action).toBe("B");
    expect(selection.candidate).toEqual(state.actionPermutation.slots[1]?.candidate);
    expect(() =>
      parseGrpoActionSelection('{"action":"B","reason":"extra"}', state.actionPermutation),
    ).toThrow("must contain exactly");
    expect(() =>
      parseGrpoActionSelection('{"action":"Z"}', state.actionPermutation),
    ).toThrow("unavailable action Z");
  });

  it("rejects routing states that cannot form a relative group", () => {
    const state = productionState();
    state.routing["candidates"] = [{ model: CHEAP, reasoningEffort: "low" }];
    state.selectorInput["candidate_pairs"] = [{ model: CHEAP, thinking_level: "low" }];

    expect(() => createGrpoAnonymousRoutingState({ state, seed: 42 })).toThrow(
      "at least two candidates",
    );
  });

  it("supports routing states with more than 26 candidates", () => {
    const state = productionState();
    const candidates = Array.from({ length: 27 }, (_, index) => ({
      model: `fireworks/model-${index}`,
      reasoningEffort: "low",
    }));
    state.routing["candidates"] = candidates;
    state.selectorInput = {
      candidate_pairs: candidates.map((candidate) => ({
        model: candidate.model,
        thinking_level: candidate.reasoningEffort,
      })),
      imported_evals: [],
      previous_decision: null,
      cost_estimates: [],
      messages: [{ role: "user", content: "Fix the failing test." }],
    };

    const anonymous = createGrpoAnonymousRoutingState({ state, seed: 42 });
    expect(anonymous.policyPrompt.actions).toContain("AA");
  });

  it("rejects malformed or identity-leaking production selector shapes", () => {
    const missingCandidates = productionState();
    delete missingCandidates.routing["candidates"];
    expect(() => createGrpoAnonymousRoutingState({ state: missingCandidates, seed: 42 })).toThrow(
      "candidates must be an array",
    );

    const duplicate = productionState();
    const duplicateCandidate = (duplicate.routing["candidates"] as unknown[])[0];
    duplicate.routing["candidates"] = [
      duplicateCandidate as never,
      duplicateCandidate as never,
    ];
    expect(() => createGrpoAnonymousRoutingState({ state: duplicate, seed: 42 })).toThrow(
      "Duplicate anonymous action candidate",
    );

    const badSelector = productionState();
    badSelector.selectorInput["candidate_pairs"] = null;
    expect(() => createGrpoAnonymousRoutingState({ state: badSelector, seed: 42 })).toThrow(
      "candidate_pairs must be an array",
    );

    const mismatch = productionState();
    mismatch.selectorInput["candidate_pairs"] = [];
    expect(() => createGrpoAnonymousRoutingState({ state: mismatch, seed: 42 })).toThrow(
      "Routing and selector candidates do not match",
    );

    const badEvals = productionState();
    badEvals.selectorInput["imported_evals"] = null;
    expect(() => createGrpoAnonymousRoutingState({ state: badEvals, seed: 42 })).toThrow(
      "imported_evals must be an array",
    );

    const badScores = productionState();
    badScores.selectorInput["imported_evals"] = [{ id: "eval", scores: null }];
    expect(() => createGrpoAnonymousRoutingState({ state: badScores, seed: 42 })).toThrow(
      "scores must be an array",
    );

    const badCosts = productionState();
    badCosts.selectorInput["cost_estimates"] = {};
    expect(() => createGrpoAnonymousRoutingState({ state: badCosts, seed: 42 })).toThrow(
      "cost_estimates must be an array or null",
    );
    expect(() => createGrpoAnonymousRoutingState({ state: productionState(), seed: 1.5 })).toThrow(
      "seed must be a safe integer",
    );
  });

  it("rejects malformed action completions", () => {
    const state = createGrpoAnonymousRoutingState({ state: productionState(), seed: 42 });
    expect(() => parseGrpoActionSelection("not json", state.actionPermutation)).toThrow(
      "not valid JSON",
    );
    expect(() => parseGrpoActionSelection('{"action":1}', state.actionPermutation)).toThrow(
      "action must be a string",
    );
    expect(() => parseGrpoActionSelection("[]", state.actionPermutation)).toThrow(
      "must be an object",
    );
  });
});

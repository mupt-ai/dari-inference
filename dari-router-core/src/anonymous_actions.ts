// Anonymous candidate-action selector protocol. Candidates are shuffled into
// anonymous action slots ("A", "B", ..., "AA", ...) and every model-identifying
// field in the selector input is replaced by its slot, so a trained policy
// cannot memorize model names or list positions. This is the canonical
// open-weight selector protocol used by Dari's SLM routing strategy; the
// named-candidate protocol in selector_input.ts/prompts.ts remains available
// for custom routers that use a general-purpose LLM selector.

import { ANONYMOUS_ACTION_SYSTEM_PROMPT } from "./prompts.js";
import {
  jsonRecord,
  jsonValue,
  requiredString,
  withoutKeys,
  type JsonObject,
  type JsonValue,
} from "./json.js";

// Deterministic random source in [0, 1). Callers own seeding so experiment
// harnesses can reproduce recorded permutations with their own PRNG.
export type Rng = () => number;

export type AnonymousActionCandidate = {
  model: string;
  reasoningEffort: string;
};

export type AnonymousActionSlot = {
  action: string;
  candidate: AnonymousActionCandidate;
};

export type AnonymousSelectorMessage = {
  role: "system" | "user";
  content: string;
};

export type AnonymousPolicyPrompt = {
  messages: [system: AnonymousSelectorMessage, user: AnonymousSelectorMessage];
  actions: string[];
};

export type AnonymousActionSelection = {
  action: string;
  candidate: AnonymousActionCandidate;
};

// Shuffles candidates into spreadsheet-style action slots A..Z, AA..AZ, ...
// with the injected rng.
export function assignAnonymousActions(
  candidates: readonly AnonymousActionCandidate[],
  rng: Rng,
): AnonymousActionSlot[] {
  if (candidates.length < 2) {
    throw new Error(`Anonymous action routing requires at least two candidates, got ${candidates.length}`);
  }
  const keys = new Set<string>();
  for (const candidate of candidates) {
    const key = candidateKey(candidate.model, candidate.reasoningEffort);
    if (keys.has(key)) throw new Error(`Duplicate anonymous action candidate ${key}`);
    keys.add(key);
  }
  return shuffled(candidates, rng).map((candidate, index) => ({
    action: actionForIndex(index),
    candidate,
  }));
}

function actionForIndex(index: number): string {
  let remaining = index;
  let action = "";
  do {
    action = String.fromCharCode("A".charCodeAt(0) + (remaining % 26)) + action;
    remaining = Math.floor(remaining / 26) - 1;
  } while (remaining >= 0);
  return action;
}

// Rewrites a named-candidate selector input (see selector_input.ts) into its
// anonymous-action form. The input must reference exactly the candidates in
// `slots`; any mismatch is an error rather than a silent partial rewrite.
export function anonymizeSelectorInput(
  selectorInput: JsonObject,
  slots: readonly AnonymousActionSlot[],
): JsonObject {
  const input = jsonRecord(structuredClone(selectorInput), "selector input");
  const byCandidate = new Map(
    slots.map((slot) => [candidateKey(slot.candidate.model, slot.candidate.reasoningEffort), slot.action]),
  );
  assertSelectorCandidates(input["candidate_pairs"], byCandidate);

  return {
    candidate_actions: slots.map((slot) => ({ action: slot.action })),
    imported_evals: anonymizeEvals(input["imported_evals"], byCandidate),
    previous_action: anonymizePreviousDecision(input["previous_decision"], byCandidate),
    cost_estimates: anonymizeCosts(input["cost_estimates"], byCandidate),
    messages: jsonValue(input["messages"], "selector input messages"),
  };
}

export function buildAnonymousPolicyPrompt(
  anonymousSelectorInput: JsonObject,
  slots: readonly AnonymousActionSlot[],
): AnonymousPolicyPrompt {
  return {
    messages: [
      { role: "system", content: ANONYMOUS_ACTION_SYSTEM_PROMPT },
      { role: "user", content: JSON.stringify(anonymousSelectorInput) },
    ],
    actions: slots.map((slot) => slot.action),
  };
}

// Parses a policy completion of the exact shape {"action":"B"} against the
// permutation's slots.
export function parseAnonymousActionSelection(
  completion: string,
  slots: readonly AnonymousActionSlot[],
): AnonymousActionSelection {
  let parsed: unknown;
  try {
    parsed = JSON.parse(completion);
  } catch {
    throw new Error("Anonymous action completion is not valid JSON");
  }
  const record = jsonRecord(parsed, "anonymous action completion");
  const keys = Object.keys(record);
  if (keys.length !== 1 || keys[0] !== "action") {
    throw new Error('Anonymous action completion must contain exactly {"action":"..."}');
  }
  const action = record["action"];
  if (typeof action !== "string") {
    throw new Error("Anonymous action completion action must be a string");
  }
  const slot = slots.find((candidate) => candidate.action === action);
  if (slot === undefined) {
    throw new Error(`Anonymous action completion selected unavailable action ${action}`);
  }
  return { action, candidate: slot.candidate };
}

// Fisher-Yates copy, drawing from the end, matching d3-array's shuffler so an
// injected rng reproduces permutations recorded by harnesses that used d3.
function shuffled<T>(items: readonly T[], rng: Rng): T[] {
  const array = [...items];
  let m = array.length;
  while (m) {
    const i = (rng() * m--) | 0;
    const t = array[m]!;
    array[m] = array[i]!;
    array[i] = t;
  }
  return array;
}

function assertSelectorCandidates(
  value: unknown,
  byCandidate: ReadonlyMap<string, string>,
): void {
  if (!Array.isArray(value)) {
    throw new Error("Selector input candidate_pairs must be an array");
  }
  const selectorKeys = new Set(
    value.map((candidate, index) => {
      const record = jsonRecord(candidate, `selector candidate[${index}]`);
      return candidateKey(
        requiredString(record["model"], `selector candidate[${index}].model`),
        requiredString(
          record["thinking_level"],
          `selector candidate[${index}].thinking_level`,
        ),
      );
    }),
  );
  if (selectorKeys.size !== byCandidate.size || [...byCandidate.keys()].some((key) => !selectorKeys.has(key))) {
    throw new Error("Routing and selector candidates do not match");
  }
}

function anonymizeEvals(
  value: unknown,
  byCandidate: ReadonlyMap<string, string>,
): JsonValue[] {
  if (!Array.isArray(value)) {
    throw new Error("Selector input imported_evals must be an array");
  }
  return value.map((entry, evalIndex) => {
    const card = jsonRecord(entry, `selector eval[${evalIndex}]`);
    const scores = card["scores"];
    if (!Array.isArray(scores)) {
      throw new Error(`selector eval[${evalIndex}].scores must be an array`);
    }
    return {
      ...withoutKeys(card, ["scores"]),
      scores: scores.map((entryScore, scoreIndex) => {
        const score = jsonRecord(
          entryScore,
          `selector eval[${evalIndex}].scores[${scoreIndex}]`,
        );
        const model = requiredString(
          score["model_id"],
          `selector eval[${evalIndex}].scores[${scoreIndex}].model_id`,
        );
        const thinkingLevel = requiredString(
          score["thinking_level"],
          `selector eval[${evalIndex}].scores[${scoreIndex}].thinking_level`,
        );
        return {
          action: actionForCandidate(byCandidate, model, thinkingLevel),
          score: jsonValue(
            score["score"],
            `selector eval[${evalIndex}].scores[${scoreIndex}].score`,
          ),
        };
      }),
    };
  });
}

function anonymizePreviousDecision(
  value: unknown,
  byCandidate: ReadonlyMap<string, string>,
): JsonValue {
  if (value === null || value === undefined) return null;
  const previous = jsonRecord(value, "selector previous_decision");
  const model = requiredString(previous["model"], "selector previous_decision.model");
  const thinkingLevel = requiredString(
    previous["thinking_level"],
    "selector previous_decision.thinking_level",
  );
  return {
    action: actionForCandidate(byCandidate, model, thinkingLevel),
  };
}

function anonymizeCosts(
  value: unknown,
  byCandidate: ReadonlyMap<string, string>,
): JsonValue {
  if (value === null || value === undefined) return null;
  if (!Array.isArray(value)) {
    throw new Error("Selector input cost_estimates must be an array or null");
  }
  return value.map((entry, index) => {
    const cost = jsonRecord(entry, `selector cost_estimates[${index}]`);
    const model = requiredString(
      cost["model"],
      `selector cost_estimates[${index}].model`,
    );
    const thinkingLevel = requiredString(
      cost["reasoning_effort"],
      `selector cost_estimates[${index}].reasoning_effort`,
    );
    return {
      action: actionForCandidate(byCandidate, model, thinkingLevel),
      ...withoutKeys(cost, ["model", "reasoning_effort"]),
    };
  });
}

function actionForCandidate(
  byCandidate: ReadonlyMap<string, string>,
  model: string,
  thinkingLevel: string,
): string {
  const action = byCandidate.get(candidateKey(model, thinkingLevel));
  if (action === undefined) {
    throw new Error(`Selector field references unavailable candidate ${model}/${thinkingLevel}`);
  }
  return action;
}

function candidateKey(model: string, thinkingLevel: string): string {
  return `${model}\u0000${thinkingLevel}`;
}

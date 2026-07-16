import { createHash } from "node:crypto";

import type { JsonObject, JsonValue } from "../types.js";
import type {
  ProductionRoutingCandidate,
  ProductionRoutingState,
} from "../routing/productionRouting.js";
import { createRng, shuffled } from "../utils/random.js";

export const GRPO_ACTION_SYSTEM_PROMPT = [
  "You are Dari's model router for a coding agent.",
  "Choose exactly one anonymous candidate action for the next agent turn.",
  "Use the visible conversation, benchmark evidence, previous action, and projected costs.",
  "Prefer a cheaper action only when it is sufficiently likely to complete the task successfully.",
  "Return only JSON matching the provided schema.",
].join(" ");

export interface GrpoActionSlot extends JsonObject {
  action: string;
  candidate: ProductionRoutingCandidate;
}

export interface GrpoActionPermutation extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_action_permutation";
  seed: number;
  slots: GrpoActionSlot[];
}

export interface GrpoSelectorMessage extends JsonObject {
  role: "system" | "user";
  content: string;
}

export interface GrpoPolicyPrompt extends JsonObject {
  messages: [system: GrpoSelectorMessage, user: GrpoSelectorMessage];
  actions: string[];
}

export interface GrpoAnonymousRoutingState extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_anonymous_routing_state";
  actionPermutation: GrpoActionPermutation;
  policyPrompt: GrpoPolicyPrompt;
}

export interface GrpoActionSelection extends JsonObject {
  action: string;
  candidate: ProductionRoutingCandidate;
}

export function createGrpoAnonymousRoutingState(args: {
  state: ProductionRoutingState;
  seed: number;
}): GrpoAnonymousRoutingState {
  const candidates = readRoutingCandidates(args.state);
  const actionPermutation = createActionPermutation(candidates, args.seed);
  const selectorInput = createAnonymousSelectorInput(
    args.state.selectorInput,
    actionPermutation.slots,
  );
  const policyPrompt = createPolicyPrompt(selectorInput, actionPermutation.slots);

  return {
    schemaVersion: 1,
    kind: "grpo_anonymous_routing_state",
    actionPermutation,
    policyPrompt,
  };
}

function createActionPermutation(
  candidates: ProductionRoutingCandidate[],
  seed: number,
): GrpoActionPermutation {
  if (candidates.length < 2) {
    throw new Error(`GRPO requires at least two post-pruning candidates, got ${candidates.length}`);
  }
  if (candidates.length > 26) {
    throw new Error(`GRPO anonymous action slots support at most 26 candidates, got ${candidates.length}`);
  }
  assertSafeSeed(seed);

  const orderedCandidates = shuffled(candidates, createRng(deriveSeed(seed, "actions")));
  const slots = orderedCandidates.map((candidate, index) => ({
    action: String.fromCharCode("A".charCodeAt(0) + index),
    candidate,
  }));
  return {
    schemaVersion: 1,
    kind: "grpo_action_permutation",
    seed,
    slots,
  };
}

function createPolicyPrompt(
  selectorInput: JsonObject,
  slots: readonly GrpoActionSlot[],
): GrpoPolicyPrompt {
  return {
    messages: [
      { role: "system", content: GRPO_ACTION_SYSTEM_PROMPT },
      { role: "user", content: JSON.stringify(selectorInput) },
    ],
    actions: slots.map((slot) => slot.action),
  };
}

export function parseGrpoActionSelection(
  completion: string,
  permutation: GrpoActionPermutation,
): GrpoActionSelection {
  let parsed: unknown;
  try {
    parsed = JSON.parse(completion);
  } catch {
    throw new Error("GRPO action completion is not valid JSON");
  }
  const record = jsonRecord(parsed, "GRPO action completion");
  const keys = Object.keys(record);
  if (keys.length !== 1 || keys[0] !== "action") {
    throw new Error('GRPO action completion must contain exactly {"action":"..."}');
  }
  const action = record["action"];
  if (typeof action !== "string") {
    throw new Error("GRPO action completion action must be a string");
  }
  const slot = permutation.slots.find((candidate) => candidate.action === action);
  if (slot === undefined) {
    throw new Error(`GRPO action completion selected unavailable action ${action}`);
  }
  return { action, candidate: slot.candidate };
}

function readRoutingCandidates(state: ProductionRoutingState): ProductionRoutingCandidate[] {
  const routing = jsonRecord(state.routing, "production routing state routing");
  const raw = routing["candidates"];
  if (!Array.isArray(raw)) {
    throw new Error("Production routing state candidates must be an array");
  }
  const candidates = raw.map((candidate, index) => {
    const record = jsonRecord(candidate, `production routing candidate[${index}]`);
    return {
      model: requiredString(record["model"], `production routing candidate[${index}].model`),
      reasoningEffort: requiredString(
        record["reasoningEffort"],
        `production routing candidate[${index}].reasoningEffort`,
      ),
    };
  });
  const keys = new Set<string>();
  for (const candidate of candidates) {
    const key = candidateKey(candidate.model, candidate.reasoningEffort);
    if (keys.has(key)) throw new Error(`Duplicate production routing candidate ${key}`);
    keys.add(key);
  }
  return candidates;
}

function createAnonymousSelectorInput(
  value: JsonObject,
  slots: readonly GrpoActionSlot[],
): JsonObject {
  const input = jsonRecord(structuredClone(value), "production selector input");
  const byCandidate = new Map(
    slots.map((slot) => [candidateKey(slot.candidate.model, slot.candidate.reasoningEffort), slot.action]),
  );
  assertSelectorCandidates(input["candidate_pairs"], byCandidate);

  return {
    candidate_actions: slots.map((slot) => ({ action: slot.action })),
    imported_evals: anonymizeEvals(input["imported_evals"], byCandidate),
    previous_action: anonymizePreviousDecision(input["previous_decision"], byCandidate),
    cost_estimates: anonymizeCosts(input["cost_estimates"], byCandidate),
    messages: jsonValue(input["messages"], "production selector input messages"),
  };
}

function assertSelectorCandidates(
  value: unknown,
  byCandidate: ReadonlyMap<string, string>,
): void {
  if (!Array.isArray(value)) {
    throw new Error("Production selector input candidate_pairs must be an array");
  }
  const selectorKeys = new Set(
    value.map((candidate, index) => {
      const record = jsonRecord(candidate, `production selector candidate[${index}]`);
      return candidateKey(
        requiredString(record["model"], `production selector candidate[${index}].model`),
        requiredString(
          record["thinking_level"],
          `production selector candidate[${index}].thinking_level`,
        ),
      );
    }),
  );
  if (selectorKeys.size !== byCandidate.size || [...byCandidate.keys()].some((key) => !selectorKeys.has(key))) {
    throw new Error("Production routing and selector candidates do not match");
  }
}

function anonymizeEvals(
  value: unknown,
  byCandidate: ReadonlyMap<string, string>,
): JsonValue[] {
  if (!Array.isArray(value)) {
    throw new Error("Production selector input imported_evals must be an array");
  }
  return value.map((entry, evalIndex) => {
    const card = jsonRecord(entry, `production selector eval[${evalIndex}]`);
    const scores = card["scores"];
    if (!Array.isArray(scores)) {
      throw new Error(`production selector eval[${evalIndex}].scores must be an array`);
    }
    return {
      ...withoutKeys(card, ["scores"]),
      scores: scores.map((entryScore, scoreIndex) => {
        const score = jsonRecord(
          entryScore,
          `production selector eval[${evalIndex}].scores[${scoreIndex}]`,
        );
        const model = requiredString(
          score["model_id"],
          `production selector eval[${evalIndex}].scores[${scoreIndex}].model_id`,
        );
        const thinkingLevel = requiredString(
          score["thinking_level"],
          `production selector eval[${evalIndex}].scores[${scoreIndex}].thinking_level`,
        );
        return {
          action: actionForCandidate(byCandidate, model, thinkingLevel),
          score: jsonValue(
            score["score"],
            `production selector eval[${evalIndex}].scores[${scoreIndex}].score`,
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
  const previous = jsonRecord(value, "production selector previous_decision");
  const model = requiredString(previous["model"], "production selector previous_decision.model");
  const thinkingLevel = requiredString(
    previous["thinking_level"],
    "production selector previous_decision.thinking_level",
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
    throw new Error("Production selector input cost_estimates must be an array or null");
  }
  return value.map((entry, index) => {
    const cost = jsonRecord(entry, `production selector cost_estimates[${index}]`);
    const model = requiredString(
      cost["model"],
      `production selector cost_estimates[${index}].model`,
    );
    const thinkingLevel = requiredString(
      cost["reasoning_effort"],
      `production selector cost_estimates[${index}].reasoning_effort`,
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
    throw new Error(`Production selector field references unavailable candidate ${model}/${thinkingLevel}`);
  }
  return action;
}

function candidateKey(model: string, thinkingLevel: string): string {
  return `${model}\u0000${thinkingLevel}`;
}

function deriveSeed(seed: number, label: string): number {
  const digest = createHash("sha256").update(`${seed}\u0000${label}`).digest();
  return digest.readUInt32BE(0);
}

function assertSafeSeed(seed: number): void {
  if (!Number.isSafeInteger(seed)) throw new Error("GRPO action seed must be a safe integer");
}

function requiredString(value: unknown, label: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`${label} must be a non-empty string`);
  }
  return value;
}

function jsonValue(value: unknown, label: string): JsonValue {
  if (value === undefined) throw new Error(`${label} is missing`);
  const serialized = JSON.stringify(value);
  if (serialized === undefined) throw new Error(`${label} is not JSON serializable`);
  return JSON.parse(serialized) as JsonValue;
}

function jsonRecord(value: unknown, label: string): Record<string, JsonValue> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, JsonValue>;
}

function withoutKeys(
  value: Readonly<Record<string, JsonValue>>,
  keys: readonly string[],
): JsonObject {
  const omitted = new Set(keys);
  return Object.fromEntries(Object.entries(value).filter(([key]) => !omitted.has(key)));
}

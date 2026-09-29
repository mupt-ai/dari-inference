// GRPO wrapper around @mupt-ai/dari-router's anonymous candidate-action
// protocol. This module owns only the training-side concerns: reading candidates
// out of a recorded production routing state, deterministic seed handling,
// and the artifact shapes persisted alongside trajectories. The protocol
// itself (action assignment, selector-input anonymization, prompt, parsing)
// is the shared core implementation.
import { createHash } from "node:crypto";

import {
  anonymizeSelectorInput,
  assignStableAnonymousActions,
  buildAnonymousPolicyPrompt,
  FIXED_TURN_COST_PROJECTED_TURNS,
  jsonRecord,
  parseAnonymousActionSelection,
  requiredString,
  type AnonymousActionSlot,
} from "@mupt-ai/dari-router/policy-engine";

import type { JsonObject } from "../types.js";
import type {
  ProductionRoutingCandidate,
  ProductionRoutingState,
} from "../routing/productionRouting.js";
import { createRng } from "../utils/random.js";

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
  // Every lease length the policy may commit the action to.
  leaseTurns: number[];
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
  leaseTurns: number;
}

export function createGrpoAnonymousRoutingState(args: {
  state: ProductionRoutingState;
  seed: number;
  leaseTurns: readonly number[];
  // The trajectory's full candidate roster. Letters are assigned over it so a
  // candidate keeps one letter for the whole loop even when context-window
  // pruning shrinks the active menu; omitted, the active set is the roster.
  allCandidates?: readonly ProductionRoutingCandidate[];
}): GrpoAnonymousRoutingState {
  assertSafeSeed(args.seed);
  const candidates = readRoutingCandidates(args.state);
  const slots = assignStableAnonymousActions(
    args.allCandidates ?? candidates,
    candidates,
    createRng(deriveSeed(args.seed, "actions")),
  );
  const selectorInput = anonymizeSelectorInput(args.state.selectorInput, slots);
  const policyPrompt = buildAnonymousPolicyPrompt(selectorInput, slots, "raw");

  return {
    schemaVersion: 1,
    kind: "grpo_anonymous_routing_state",
    actionPermutation: {
      schemaVersion: 1,
      kind: "grpo_action_permutation",
      seed: args.seed,
      slots: slots.map(grpoSlot),
    },
    policyPrompt: {
      messages: [
        {
          role: "system",
          content: `${policyPrompt.messages[0].content}\n${leaseRangeInstruction(args.leaseTurns)}`,
        },
        { role: "user", content: policyPrompt.messages[1].content },
      ],
      actions: [...policyPrompt.actions],
      leaseTurns: [...args.leaseTurns],
    },
  };
}

export function parseGrpoActionSelection(
  completion: string,
  permutation: GrpoActionPermutation,
  leaseTurns: readonly number[],
): GrpoActionSelection {
  const selection = parseAnonymousActionSelection(
    completion,
    permutation.slots.map(coreSlot),
    leaseTurns,
  );
  if (selection.turns === undefined) throw new Error("GRPO policy completion has no lease turns");
  return {
    action: selection.action,
    candidate: {
      model: selection.candidate.model,
      reasoningEffort: selection.candidate.reasoningEffort,
    },
    leaseTurns: selection.turns,
  };
}

// The shared router prompt prices leases at fixed horizons; training lets the
// policy pick any length in a range, so it states the range explicitly.
function leaseRangeInstruction(leaseTurns: readonly number[]): string {
  if (leaseTurns.length === 0) throw new Error("GRPO policy prompt requires lease turn options");
  const minimum = Math.min(...leaseTurns);
  const maximum = Math.max(...leaseTurns);
  return (
    `Answer with {"action": <letter>, "turns": <lease length>}, where turns is any whole number from ${minimum} to ${maximum}. ` +
    `Costs are projected only at ${FIXED_TURN_COST_PROJECTED_TURNS.join(", ")} turns; judge other lengths from those.`
  );
}

function grpoSlot(slot: AnonymousActionSlot): GrpoActionSlot {
  return {
    action: slot.action,
    candidate: {
      model: slot.candidate.model,
      reasoningEffort: slot.candidate.reasoningEffort,
    },
  };
}

function coreSlot(slot: GrpoActionSlot): AnonymousActionSlot {
  return {
    action: slot.action,
    candidate: {
      model: slot.candidate.model,
      reasoningEffort: slot.candidate.reasoningEffort,
    },
  };
}

function readRoutingCandidates(state: ProductionRoutingState): ProductionRoutingCandidate[] {
  const routing = jsonRecord(state.routing, "production routing state routing");
  const raw = routing["candidates"];
  if (!Array.isArray(raw)) {
    throw new Error("Production routing state candidates must be an array");
  }
  return raw.map((candidate, index) => {
    const record = jsonRecord(candidate, `production routing candidate[${index}]`);
    return {
      model: requiredString(record["model"], `production routing candidate[${index}].model`),
      reasoningEffort: requiredString(
        record["reasoningEffort"],
        `production routing candidate[${index}].reasoningEffort`,
      ),
    };
  });
}

function deriveSeed(seed: number, label: string): number {
  const digest = createHash("sha256").update(`${seed}\u0000${label}`).digest();
  return digest.readUInt32BE(0);
}

function assertSafeSeed(seed: number): void {
  if (!Number.isSafeInteger(seed)) throw new Error("GRPO action seed must be a safe integer");
}

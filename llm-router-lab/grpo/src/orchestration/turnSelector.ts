import { createHash } from "node:crypto";
import { join } from "node:path";

import type { SandboxNodeState } from "../agent/types.js";
import { parseModelSpec } from "../models/modelRegistry.js";
import type { ProductionRoutingExperiment } from "../routing/productionRouting.js";
import { writeJson } from "../storage/jsonl.js";
import type { JsonObject, ModelRef } from "../types.js";
import {
  createGrpoAnonymousRoutingState,
  parseGrpoActionSelection,
} from "./actionPermutation.js";
import { GrpoPolicyClient, type GrpoPolicySample } from "./policyClient.js";
import { routingRequestForNodeState } from "./routingRequest.js";

export interface GrpoTurnDecision extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_turn_decision";
  trajectoryId: string;
  turnIndex: number;
  actionSeed: number;
  sampleSeed: number;
  action: string;
  candidate: {
    model: string;
    reasoningEffort: string;
  };
  anonymousState: ReturnType<typeof createGrpoAnonymousRoutingState>;
  sample: GrpoPolicySample;
  artifactPath: string;
}

export class GrpoTrajectoryTurnSelector {
  readonly decisions: GrpoTurnDecision[];
  private policyVersion: number | undefined;

  constructor(
    private readonly options: {
      experiment: ProductionRoutingExperiment;
      evals: JsonObject[];
      policyClient: GrpoPolicyClient;
      groupSeed: number;
      trajectoryId: string;
      artifactsRoot: string;
      routerHistoryCharBudget?: number | undefined;
      existingDecisions?: GrpoTurnDecision[] | undefined;
    },
  ) {
    this.decisions = [...(options.existingDecisions ?? [])];
    const versions = new Set(this.decisions.map((decision) => decision.sample.policyVersion));
    if (versions.size > 1) {
      throw new Error(
        `GRPO trajectory ${options.trajectoryId} has mixed recorded policy versions: ${[...versions].join(", ")}`,
      );
    }
    for (const decision of this.decisions) {
      if (decision.trajectoryId !== options.trajectoryId) {
        throw new Error(
          `GRPO recorded decision trajectory ${decision.trajectoryId} does not match ${options.trajectoryId}`,
        );
      }
    }
    this.policyVersion = [...versions][0];
  }

  async modelForTurn(turnIndex: number, nodeState: SandboxNodeState): Promise<ModelRef> {
    const previousCandidate = this.decisions.at(-1)?.candidate;
    const routingState = await this.options.experiment.buildRoutingState({
      request: routingRequestForNodeState(
        nodeState,
        this.options.routerHistoryCharBudget === undefined
          ? {}
          : { historyCharBudget: this.options.routerHistoryCharBudget },
      ),
      evals: this.options.evals,
      ...(previousCandidate === undefined
        ? {}
        : { previousDecision: { ...previousCandidate, reason: "" } }),
    });
    const actionSeed = deriveSeed(this.options.groupSeed, `action-turn-${turnIndex}`);
    const anonymousState = createGrpoAnonymousRoutingState({
      state: routingState,
      seed: actionSeed,
    });
    const messages = anonymousState.selectorRequest["messages"];
    if (!Array.isArray(messages)) throw new Error("GRPO selector request messages are missing");
    const actions = anonymousState.actionPermutation.slots.map((slot) => slot.action);
    const sampleSeed = deriveSeed(
      this.options.groupSeed,
      `sample-${this.options.trajectoryId}-turn-${turnIndex}`,
    );
    const sample = await this.options.policyClient.sample({
      messages: messages as JsonObject[],
      actions,
      seed: sampleSeed,
    });
    if (this.policyVersion !== undefined && sample.policyVersion !== this.policyVersion) {
      throw new Error(
        `GRPO policy changed within trajectory ${this.options.trajectoryId}: ${this.policyVersion} -> ${sample.policyVersion}`,
      );
    }
    this.policyVersion = sample.policyVersion;
    const selection = parseGrpoActionSelection(
      sample.completion,
      anonymousState.actionPermutation,
    );
    const artifactPath = join(
      this.options.artifactsRoot,
      this.options.trajectoryId,
      `turn-${String(turnIndex + 1).padStart(3, "0")}`,
      "routing-decision.json",
    );
    const decision: GrpoTurnDecision = {
      schemaVersion: 1,
      kind: "grpo_turn_decision",
      trajectoryId: this.options.trajectoryId,
      turnIndex,
      actionSeed,
      sampleSeed,
      action: selection.action,
      candidate: selection.candidate,
      anonymousState,
      sample,
      artifactPath,
    };
    await writeJson(artifactPath, decision);
    this.decisions.push(decision);
    return parseModelSpec(
      `${selection.candidate.model}:${selection.candidate.reasoningEffort}`,
    );
  }

  expectedPolicyVersion(): number {
    if (this.policyVersion === undefined) {
      throw new Error(`GRPO trajectory ${this.options.trajectoryId} has no policy decisions`);
    }
    return this.policyVersion;
  }
}

function deriveSeed(seed: number, label: string): number {
  if (!Number.isSafeInteger(seed)) throw new Error("GRPO group seed must be a safe integer");
  const digest = createHash("sha256").update(`${seed}\u0000${label}`).digest();
  return digest.readUInt32BE(0);
}

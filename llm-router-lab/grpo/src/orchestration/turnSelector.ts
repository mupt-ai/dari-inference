import { createHash } from "node:crypto";
import { join } from "node:path";

import type { ModelTurnSelection } from "../agent/trajectoryTypes.js";
import type { SandboxNodeState } from "../agent/types.js";
import { parseModelSpec } from "../models/modelRegistry.js";
import {
  type ProductionRoutingExperiment,
  type ProductionRoutingCandidate,
  type ProductionRoutedInteractionResult,
  type ProductionRoutingPreviousDecision,
  type ProductionRoutingState,
  type ProductionSelectorAdapter,
  type ProductionSelectorAdapterArgs,
  type ProductionSelectorRun,
} from "../routing/productionRouting.js";
import {
  createRoutedAgentStream,
} from "../routing/routedAgentStream.js";
import { writeJson } from "../storage/json.js";
import type { JsonObject, ModelRef } from "../types.js";
import {
  createGrpoAnonymousRoutingState,
  parseGrpoActionSelection,
} from "./actionPermutation.js";
import { GrpoPolicyClient } from "./policyClient.js";
import type { GrpoPolicySample } from "./policyProtocol.js";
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
  servedCandidate?: {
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

  async runtimeSelectionForTurn(
    turnIndex: number,
    nodeState: SandboxNodeState,
  ): Promise<ModelTurnSelection> {
    const request = this.routingRequestForTurn(nodeState);
    const previousCandidate = this.previousCandidate();
    const routingState = await this.routingStateForRequest(request);
    const candidates = routingCandidates(routingState);
    const placeholderCandidate =
      this.options.experiment.speculativeRouting &&
      previousCandidate !== undefined &&
      candidates.some((candidate) => sameCandidate(candidate, previousCandidate))
        ? previousCandidate
        : candidates[0]!;
    let selectorRunPromise: Promise<ProductionSelectorRun> | undefined;
    let sampledDecisionPromise: Promise<GrpoTurnDecision> | undefined;
    let recordDecisionPromise: Promise<void> | undefined;
    let resolvedModelRef: ModelRef | undefined;
    const selectorAdapter: ProductionSelectorAdapter = async (selectorArgs) => {
      sampledDecisionPromise ??= this.sampleDecisionForState(turnIndex, {
        routing: { candidates: selectorArgs.candidates },
        selectorInput: selectorArgs.selectorInput,
      }).catch((error: unknown) => {
        sampledDecisionPromise = undefined;
        throw error;
      });
      selectorRunPromise ??= sampledDecisionPromise.then((decision) => {
        const selectorRun = selectorRunForDecision(selectorArgs, decision);
        assertSelectorRunMatchesProductionValidation(selectorArgs, selectorRun);
        return selectorRun;
      }).catch((error: unknown) => {
        selectorRunPromise = undefined;
        throw error;
      });
      return selectorRunPromise;
    };
    const streamFn = createRoutedAgentStream({
      experiment: this.options.experiment,
      evals: this.options.evals,
      selectorAdapter,
      request,
      ...(previousCandidate === undefined
        ? {}
        : { previousDecision: previousDecision(previousCandidate) }),
      onRoutedModelRef: (modelRef) => {
        resolvedModelRef = modelRef;
      },
      onResult: async (result) => {
        if (sampledDecisionPromise === undefined) {
          throw new Error("GRPO routed runtime completed without a selector decision");
        }
        recordDecisionPromise ??= sampledDecisionPromise.then(async (decision) =>
          await this.recordDecision(decision, servedCandidateFromRuntimeResult(result))
        ).catch((error: unknown) => {
          recordDecisionPromise = undefined;
          throw error;
        });
        await recordDecisionPromise;
      },
    });
    return {
      modelRef: candidateModelRef(placeholderCandidate),
      streamFn,
      resolvedModelRef: () => resolvedModelRef,
    };
  }

  private routingRequestForTurn(nodeState: SandboxNodeState): JsonObject {
    return routingRequestForNodeState(
      nodeState,
      this.options.routerHistoryCharBudget === undefined
        ? {}
        : { historyCharBudget: this.options.routerHistoryCharBudget },
    );
  }

  private async routingStateForRequest(request: JsonObject): Promise<ProductionRoutingState> {
    const previousCandidate = this.previousCandidate();
    return this.options.experiment.buildRoutingState({
      request,
      evals: this.options.evals,
      ...(previousCandidate === undefined
        ? {}
        : { previousDecision: previousDecision(previousCandidate) }),
    });
  }

  private previousCandidate(): ProductionRoutingCandidate | undefined {
    const decision = this.decisions.at(-1);
    return decision?.servedCandidate ?? decision?.candidate;
  }

  private async sampleDecisionForState(
    turnIndex: number,
    routingState: ProductionRoutingState,
  ): Promise<GrpoTurnDecision> {
    const actionSeed = deriveSeed(this.options.groupSeed, `action-turn-${turnIndex}`);
    const anonymousState = createGrpoAnonymousRoutingState({
      state: routingState,
      seed: actionSeed,
    });
    const sampleSeed = deriveSeed(
      this.options.groupSeed,
      `sample-${this.options.trajectoryId}-turn-${turnIndex}`,
    );
    const sample = await this.options.policyClient.sample({
      ...anonymousState.policyPrompt,
      seed: sampleSeed,
    });
    if (this.policyVersion !== undefined && sample.policyVersion !== this.policyVersion) {
      throw new Error(
        `GRPO policy changed within trajectory ${this.options.trajectoryId}: ${this.policyVersion} -> ${sample.policyVersion}`,
      );
    }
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
    return decision;
  }

  private async recordDecision(
    decision: GrpoTurnDecision,
    servedCandidate: ProductionRoutingCandidate,
  ): Promise<void> {
    const recorded = { ...decision, servedCandidate };
    await writeJson(recorded.artifactPath, recorded);
    this.decisions.push(recorded);
    this.policyVersion = recorded.sample.policyVersion;
  }

  expectedPolicyVersion(): number {
    if (this.policyVersion === undefined) {
      throw new Error(`GRPO trajectory ${this.options.trajectoryId} has no policy decisions`);
    }
    return this.policyVersion;
  }
}

function previousDecision(
  candidate: ProductionRoutingCandidate,
): ProductionRoutingPreviousDecision {
  return { ...candidate, reason: "" };
}

function selectorRunForDecision(
  selectorArgs: ProductionSelectorAdapterArgs,
  decision: GrpoTurnDecision,
): ProductionSelectorRun {
  const fallbackDecision = fallbackForDecision(selectorArgs, decision.candidate);
  return {
    decision: {
      selectedModel: decision.candidate.model,
      reasoningEffort: decision.candidate.reasoningEffort,
      reason: `GRPO policy selected anonymous action ${decision.action}.`,
    },
    ...(fallbackDecision === undefined ? {} : { fallbackDecision }),
    selectorModel: `grpo-policy-v${decision.sample.policyVersion}`,
    candidates: selectorArgs.candidates,
    selectorInput: selectorArgs.selectorInput,
    selectorRequest: selectorArgs.selectorRequest,
    outputText: decision.sample.completion,
    usage: {
      policy_version: decision.sample.policyVersion,
      completion_token_count: decision.sample.completionTokenIds.length,
    },
    latencyMs: Date.now() - selectorArgs.startedAt,
  };
}

function assertSelectorRunMatchesProductionValidation(
  selectorArgs: ProductionSelectorAdapterArgs,
  run: ProductionSelectorRun,
): void {
  const selected = {
    model: run.decision.selectedModel,
    reasoningEffort: run.decision.reasoningEffort,
  };
  if (!selectorArgs.candidates.some((candidate) => sameCandidate(candidate, selected))) {
    throw new Error("GRPO selector selected a candidate outside the production candidate set");
  }
  const eligibleFallbacks = selectorArgs.candidates.filter(
    (candidate) =>
      candidate.model !== selected.model &&
      (selectorArgs.fallbackRequiresDifferentProvider !== true ||
        providerForModel(candidate.model) !== providerForModel(selected.model)),
  );
  if (selectorArgs.modelFallbackEnabled !== true) {
    if (run.fallbackDecision !== undefined) {
      throw new Error("GRPO selector returned a fallback when production fallback is disabled");
    }
    return;
  }
  if (eligibleFallbacks.length === 0) {
    if (run.fallbackDecision !== undefined) {
      throw new Error("GRPO selector returned a fallback without an eligible production fallback");
    }
    return;
  }
  if (run.fallbackDecision === undefined) {
    throw new Error("GRPO selector did not return an eligible production fallback");
  }
  const fallback = {
    model: run.fallbackDecision.selectedModel,
    reasoningEffort: run.fallbackDecision.reasoningEffort,
  };
  if (!eligibleFallbacks.some((candidate) => sameCandidate(candidate, fallback))) {
    throw new Error("GRPO selector fallback is outside the eligible production fallback set");
  }
}

function fallbackForDecision(
  selectorArgs: ProductionSelectorAdapterArgs,
  selected: ProductionRoutingCandidate,
): ProductionSelectorRun["fallbackDecision"] {
  if (selectorArgs.modelFallbackEnabled !== true) return undefined;
  const selectedProvider = providerForModel(selected.model);
  const fallback = selectorArgs.candidates.find(
    (candidate) =>
      candidate.model !== selected.model &&
      (selectorArgs.fallbackRequiresDifferentProvider !== true ||
        providerForModel(candidate.model) !== selectedProvider),
  );
  if (fallback === undefined) return undefined;
  return {
    selectedModel: fallback.model,
    reasoningEffort: fallback.reasoningEffort,
    reason: "Fallback candidate for GRPO-selected route.",
  };
}

function sameCandidate(
  left: ProductionRoutingCandidate,
  right: ProductionRoutingCandidate,
): boolean {
  return left.model === right.model && left.reasoningEffort === right.reasoningEffort;
}

function routingCandidates(state: ProductionRoutingState): ProductionRoutingCandidate[] {
  const candidates = state.routing["candidates"];
  if (!Array.isArray(candidates) || candidates.length === 0) {
    throw new Error("GRPO routed runtime requires at least one production candidate");
  }
  return candidates.map((candidate, index) => productionCandidate(candidate, index));
}

function productionCandidate(candidate: unknown, index: number): ProductionRoutingCandidate {
  if (typeof candidate !== "object" || candidate === null || Array.isArray(candidate)) {
    throw new Error(index === 0
      ? "GRPO routed runtime first production candidate is invalid"
      : `GRPO routed runtime production candidate ${index} is invalid`);
  }
  const record = candidate as Record<string, unknown>;
  const model = record["model"];
  const reasoningEffort = record["reasoningEffort"];
  if (typeof model !== "string" || typeof reasoningEffort !== "string") {
    throw new Error(index === 0
      ? "GRPO routed runtime first production candidate identity is invalid"
      : `GRPO routed runtime production candidate ${index} identity is invalid`);
  }
  return { model, reasoningEffort };
}

function candidateModelRef(candidate: ProductionRoutingCandidate): ModelRef {
  return parseModelSpec(`${candidate.model}:${candidate.reasoningEffort}`);
}

function servedCandidateFromRuntimeResult(
  result: ProductionRoutedInteractionResult,
): ProductionRoutingCandidate {
  return {
    model: result.routing.selectedModel,
    reasoningEffort: result.routing.reasoningEffort,
  };
}

function providerForModel(model: string): string {
  return (model.split("/", 1)[0] ?? model).toLowerCase();
}

function deriveSeed(seed: number, label: string): number {
  if (!Number.isSafeInteger(seed)) throw new Error("GRPO group seed must be a safe integer");
  const digest = createHash("sha256").update(`${seed}\u0000${label}`).digest();
  return digest.readUInt32BE(0);
}

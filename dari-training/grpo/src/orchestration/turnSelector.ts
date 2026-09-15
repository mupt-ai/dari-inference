import { createHash } from "node:crypto";
import { join } from "node:path";

import {
  compactRoutingHistory,
  type AnonymousEvalScoreFormat,
} from "@mupt-ai/dari-router/policy-engine";

import type { ModelTurnSelection } from "../agent/trajectoryTypes.js";
import type { SandboxNodeState } from "../agent/types.js";
import { parseModelSpec } from "../models/modelRegistry.js";
import {
  type ProductionInteractionRequest,
  type ProductionRoutingExperiment,
  type ProductionRoutingCandidate,
  type ProductionRoutedInteractionResult,
  type ProductionRoutingPreviousDecision,
  type ProductionRoutingState,
  type ProductionSelectorAdapter,
  type ProductionSelectorAdapterArgs,
  type ProductionSelectorRun,
} from "../routing/productionRouting.js";
import { interactionRequestForNodeState } from "../routing/interactionRequest.js";
import { createRoutedAgentStream } from "../routing/routedAgentStream.js";
import { writeJson } from "../storage/json.js";
import type { JsonObject, ModelRef } from "../types.js";
import {
  createGrpoAnonymousRoutingState,
  parseGrpoActionSelection,
} from "./actionPermutation.js";
import { GrpoPolicyClient } from "./policyClient.js";
import type { GrpoPolicySample } from "./policyProtocol.js";
import { leaseHistoryForTurn } from "./leaseHistory.js";

export interface GrpoTurnDecision extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_turn_decision";
  trajectoryId: string;
  turnIndex: number;
  actionSeed: number;
  sampleSeed: number;
  action: string;
  // Turns this decision committed to; absent when the run routes per turn.
  leaseTurns?: number;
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
  private readonly promptCacheKey: string;
  private readonly prefixHits: JsonObject[] = [];
  private policyVersion: number | undefined;
  // Routing state captured decisionTurnLag turns before the active lease
  // expires; the next decision samples from it. Persisted alongside the turn
  // artifacts and restored on resume via restoredLeaseObservation.
  private pendingLeaseObservation: ProductionRoutingState | undefined;
  // The pair production actually served on the latest turn. Mid-lease
  // fallback can differ from the lease's committed candidate, and routing
  // state must reflect what really ran.
  private lastServedCandidate: ProductionRoutingCandidate | undefined;

  constructor(
    private readonly options: {
      experiment: ProductionRoutingExperiment;
      evals: JsonObject[];
      policyClient: GrpoPolicyClient;
      groupId: string;
      groupSeed: number;
      trajectoryId: string;
      // The group's full eligible candidate roster; anonymous action letters
      // are assigned over it so they stay fixed for the whole trajectory even
      // when context-window pruning shrinks the per-decision menu.
      allCandidates?: ProductionRoutingCandidate[] | undefined;
      artifactsRoot: string;
      routerHistoryCharBudget?: number | undefined;
      // Turn commitments offered to the policy; empty routes one turn at a time.
      leaseTurns?: number[] | undefined;
      // How many turns before lease expiry the next decision's observation is
      // captured. Mirrors a deployment that prefetches the routing decision so
      // the switch adds no latency: training needs only the information set to
      // match, so the capture is synchronous here.
      decisionTurnLag?: number | undefined;
      // Benchmark evidence format in the policy prompt; defaults to standing.
      evalScoreFormat?: AnonymousEvalScoreFormat | undefined;
      existingDecisions?: GrpoTurnDecision[] | undefined;
      // Lag-captured routing state restored from artifacts on resume, so the
      // post-lease decision keeps training's information set across restarts.
      restoredLeaseObservation?: ProductionRoutingState | undefined;
      // Warm prefix chain restored from artifacts on resume, so cost
      // estimation and cache-aware pruning see the same warmth an
      // uninterrupted run would.
      restoredPrefixHits?: JsonObject[] | undefined;
      // The served pair recovered from the same artifact, so previousCandidate
      // reflects mid-lease fallback across restarts.
      restoredServedCandidate?: ProductionRoutingCandidate | undefined;
    },
  ) {
    this.decisions = [...(options.existingDecisions ?? [])];
    this.pendingLeaseObservation = options.restoredLeaseObservation;
    this.prefixHits.push(...(options.restoredPrefixHits ?? []));
    this.lastServedCandidate = options.restoredServedCandidate;
    this.promptCacheKey = grpoTrajectoryPromptCacheKey(
      options.groupId,
      options.trajectoryId,
    );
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
    const interaction = this.routingInteractionForTurn(nodeState);
    const prefixHits = [...this.prefixHits];
    const previousCandidate = this.previousCandidate();
    const routingState = await this.routingStateForInteraction(interaction, prefixHits);
    const selectorState = this.selectorStateForTurn(routingState, nodeState, turnIndex);
    const candidates = routingCandidates(routingState);
    let lease = this.activeLease(turnIndex);
    // Production prunes candidates whose context window the conversation has
    // outgrown. A lease on a pruned candidate cannot be served, so it ends
    // early and this turn gets a fresh policy decision from the surviving
    // set instead of failing the trajectory.
    if (
      lease !== undefined &&
      !candidates.some((candidate) => sameCandidate(candidate, lease!.decision.candidate))
    ) {
      // The stash was captured for the dead lease's scheduled end; the fresh
      // decision this turn must see current state, not that lagged snapshot.
      this.pendingLeaseObservation = undefined;
      lease = undefined;
    }
    if (lease !== undefined) {
      const lag = this.options.decisionTurnLag ?? 0;
      const stashTurn = lease.endTurn - lag;
      if (lag > 0 && turnIndex === stashTurn && stashTurn > lease.decision.turnIndex) {
        this.pendingLeaseObservation = selectorState;
        // Persisted so a resume between the stash and the post-lease decision
        // still decides from the lag-captured state the run trained on.
        await writeJson(this.leaseObservationPath(stashTurn), {
          schemaVersion: 1,
          kind: "grpo_lease_observation",
          trajectoryId: this.options.trajectoryId,
          turnIndex: stashTurn,
          forTurn: lease.endTurn,
          state: selectorState,
        });
      }
      return this.leasedSelectionForTurn(lease.decision, candidates, interaction);
    }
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
        selectorInput: {
          ...selectorArgs.selectorInput,
          task: selectorState.selectorInput["task"] ?? null,
          lease_history: selectorState.selectorInput["lease_history"] ?? [],
        },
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
      interaction,
      ...(prefixHits.length === 0 ? {} : { prefixHits }),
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
        const served = servedCandidateFromRuntimeResult(result);
        if (served !== undefined) this.lastServedCandidate = served;
        recordDecisionPromise ??= sampledDecisionPromise.then(async (decision) =>
          await this.recordDecision(
            decision,
            served,
            result.prefixHit,
          )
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

  private routingInteractionForTurn(nodeState: SandboxNodeState) {
    // The provider-bound interaction always carries the full conversation; the
    // router history budget applies only to the policy's selector view in
    // sampleDecisionForState.
    return interactionRequestForNodeState(nodeState, {
      promptCacheKey: this.promptCacheKey,
    });
  }

  private compactedSelectorState(state: ProductionRoutingState): ProductionRoutingState {
    const budget = this.options.routerHistoryCharBudget;
    if (budget === undefined) return state;
    const messages = state.selectorInput["messages"];
    if (!Array.isArray(messages)) return state;
    return {
      ...state,
      selectorInput: {
        ...state.selectorInput,
        messages: compactRoutingHistory(messages as JsonObject[], budget),
      },
    };
  }

  private selectorStateForTurn(
    state: ProductionRoutingState,
    nodeState: SandboxNodeState,
    turnIndex: number,
  ): ProductionRoutingState {
    const candidateKeys = new Set(
      routingCandidates(state).map((candidate) =>
        `${candidate.model}\u0000${candidate.reasoningEffort}`
      ),
    );
    const leaseHistory = leaseHistoryForTurn({
      decisions: this.decisions,
      messages: nodeState.messages,
      turnIndex,
    }).filter((entry) =>
      candidateKeys.has(`${entry.candidate.model}\u0000${entry.candidate.thinking_level}`)
    );
    return {
      ...state,
      selectorInput: {
        ...state.selectorInput,
        lease_history: leaseHistory,
      },
    };
  }

  private async routingStateForInteraction(
    interaction: ProductionInteractionRequest,
    prefixHits: JsonObject[],
  ): Promise<ProductionRoutingState> {
    const previousCandidate = this.previousCandidate();
    return this.options.experiment.buildRoutingState({
      interaction,
      evals: this.options.evals,
      ...(prefixHits.length === 0 ? {} : { prefixHits }),
      ...(previousCandidate === undefined
        ? {}
        : { previousDecision: previousDecision(previousCandidate) }),
    });
  }

  private previousCandidate(): ProductionRoutingCandidate | undefined {
    const decision = this.decisions.at(-1);
    return this.lastServedCandidate ?? decision?.servedCandidate ?? decision?.candidate;
  }

  // The last decision while its committed turns still cover this turn.
  private activeLease(
    turnIndex: number,
  ): { decision: GrpoTurnDecision; endTurn: number } | undefined {
    const decision = this.decisions.at(-1);
    if (decision?.leaseTurns === undefined) return undefined;
    const endTurn = decision.turnIndex + decision.leaseTurns;
    return turnIndex < endTurn ? { decision, endTurn } : undefined;
  }

  // A leased turn keeps serving the lease's candidate without consulting the
  // policy; only prefix-hit tracking advances, so the cache chain the cost
  // estimator sees stays real across the lease.
  private leasedSelectionForTurn(
    decision: GrpoTurnDecision,
    candidates: ProductionRoutingCandidate[],
    interaction: ProductionInteractionRequest,
  ): ModelTurnSelection {
    // Holds serve the policy-committed pair, matching production where held
    // turns follow next_model. What actually served (speculative or fallback)
    // still reaches routing state via lastServedCandidate; the commitment
    // itself stays on the credited action.
    const leasedCandidate = decision.candidate;
    if (!candidates.some((candidate) => sameCandidate(candidate, leasedCandidate))) {
      throw new Error("GRPO leased candidate left the production candidate set mid-lease");
    }
    let resolvedModelRef: ModelRef | undefined;
    const selectorAdapter: ProductionSelectorAdapter = async (selectorArgs) =>
      selectorRunForDecision(selectorArgs, decision);
    const streamFn = createRoutedAgentStream({
      experiment: this.options.experiment,
      evals: this.options.evals,
      selectorAdapter,
      interaction,
      ...(this.prefixHits.length === 0 ? {} : { prefixHits: [...this.prefixHits] }),
      previousDecision: previousDecision(leasedCandidate),
      onRoutedModelRef: (modelRef) => {
        resolvedModelRef = modelRef;
      },
      onResult: async (result) => {
        const served = servedCandidateFromRuntimeResult(result);
        if (served !== undefined) this.lastServedCandidate = served;
        if (result.prefixHit !== undefined || served !== undefined) {
          if (result.prefixHit !== undefined) this.prefixHits.push(result.prefixHit);
          await this.persistPrefixHits();
        }
      },
    });
    return {
      modelRef: candidateModelRef(leasedCandidate),
      streamFn,
      resolvedModelRef: () => resolvedModelRef,
    };
  }

  private async sampleDecisionForState(
    turnIndex: number,
    routingState: ProductionRoutingState,
  ): Promise<GrpoTurnDecision> {
    // A pending lease observation replaces this turn's state: the decision is
    // made from the context captured decisionTurnLag turns before the lease
    // expired, matching a deployment that prefetches the reroute.
    const observed = this.pendingLeaseObservation ?? routingState;
    const leaseMenu = this.options.leaseTurns ?? [];
    const actionSeed = deriveSeed(
      this.options.groupSeed,
      `action-trajectory-${this.options.trajectoryId}`,
    );
    const anonymousState = createGrpoAnonymousRoutingState({
      state: this.compactedSelectorState(observed),
      seed: actionSeed,
      leaseTurns: leaseMenu,
      ...(this.options.evalScoreFormat === undefined
        ? {}
        : { evalScoreFormat: this.options.evalScoreFormat }),
      ...(this.options.allCandidates === undefined
        ? {}
        : { allCandidates: this.options.allCandidates }),
    });
    const sampleSeed = deriveSeed(
      this.options.groupSeed,
      `sample-${this.options.trajectoryId}-turn-${turnIndex}`,
    );
    const sample = await this.options.policyClient.sample({
      ...anonymousState.policyPrompt,
      seed: sampleSeed,
    });
    // Consumed only now: a failed sample keeps the lag-captured observation so
    // a same-turn retry still decides from the state it trained on.
    this.pendingLeaseObservation = undefined;
    if (this.policyVersion !== undefined && sample.policyVersion !== this.policyVersion) {
      throw new Error(
        `GRPO policy changed within trajectory ${this.options.trajectoryId}: ${this.policyVersion} -> ${sample.policyVersion}`,
      );
    }
    const selection = parseGrpoActionSelection(
      sample.completion,
      anonymousState.actionPermutation,
      leaseMenu,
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
      ...(selection.leaseTurns === undefined ? {} : { leaseTurns: selection.leaseTurns }),
      candidate: selection.candidate,
      anonymousState,
      sample,
      artifactPath,
    };
    return decision;
  }

  // The warm chain is tiny relative to turn traces and rewriting it whole
  // keeps the artifact consistent with memory at every append.
  private async persistPrefixHits(): Promise<void> {
    await writeJson(
      join(this.options.artifactsRoot, this.options.trajectoryId, "prefix-hits.json"),
      {
        schemaVersion: 1,
        kind: "grpo_prefix_hits",
        trajectoryId: this.options.trajectoryId,
        hits: this.prefixHits,
        // The pair production actually served last, which mid-lease fallback
        // can move off the anchor's committed candidate.
        lastServedCandidate: this.lastServedCandidate ?? null,
      },
    );
  }

  private leaseObservationPath(stashTurn: number): string {
    return join(
      this.options.artifactsRoot,
      this.options.trajectoryId,
      `turn-${String(stashTurn + 1).padStart(3, "0")}`,
      "lease-observation.json",
    );
  }

  private async recordDecision(
    decision: GrpoTurnDecision,
    servedCandidate: ProductionRoutingCandidate,
    prefixHit: JsonObject | undefined,
  ): Promise<void> {
    const recorded = { ...decision, servedCandidate };
    // The chain lands before the decision: a crash between the writes leaves
    // at most an orphan chain, never a recorded decision whose resume would
    // rebuild routing state from a stale prefix.
    if (prefixHit !== undefined) this.prefixHits.push(prefixHit);
    await this.persistPrefixHits();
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

export function grpoTrajectoryPromptCacheKey(
  groupId: string,
  trajectoryId: string,
): string {
  if (groupId.length === 0) throw new Error("GRPO group id must not be empty");
  if (trajectoryId.length === 0) throw new Error("GRPO trajectory id must not be empty");
  const digest = createHash("sha256")
    .update("grpo-trajectory-cache-v1\u0000")
    .update(groupId)
    .update("\u0000")
    .update(trajectoryId)
    .digest("hex");
  return `grpo-${digest.slice(0, 59)}`;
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
  return {
    decision: {
      selectedModel: decision.candidate.model,
      reasoningEffort: decision.candidate.reasoningEffort,
      reason: decision.sample.reasoning?.trim() ||
        `GRPO policy selected anonymous action ${decision.action}.`,
    },
    selectorModel: `grpo-policy-v${decision.sample.policyVersion}`,
    candidates: selectorArgs.candidates,
    selectorInput: selectorArgs.selectorInput,
    selectorRequest: selectorArgs.selectorRequest,
    outputText: decision.sample.reasoning === undefined
      ? decision.sample.completion
      : `<think>${decision.sample.reasoning}</think>${decision.sample.completion}`,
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

function deriveSeed(seed: number, label: string): number {
  if (!Number.isSafeInteger(seed)) throw new Error("GRPO group seed must be a safe integer");
  const digest = createHash("sha256").update(`${seed}\u0000${label}`).digest();
  return digest.readUInt32BE(0);
}

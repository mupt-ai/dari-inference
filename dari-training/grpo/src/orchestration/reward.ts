import type { JsonObject } from "../types.js";

export const DEFAULT_GRPO_COST_PENALTY_WEIGHT = 0.05;
export const DEFAULT_GRPO_AGENT_STEP_PENALTY_WEIGHT = 0;

export interface GrpoTrajectoryOutcome {
  trajectoryId: string;
  testsPassed: boolean;
  costUsd: number;
  turnCount?: number;
  modelCallCount?: number;
  preferredActionShare?: number;
  // Thinking tokens the policy spent across this trajectory's routing
  // decisions. Nothing in the policy gradient discourages a longer rationale,
  // so this is the only place verbosity is priced.
  thinkingTokenCount?: number;
}

export interface GrpoTrajectoryReward extends JsonObject {
  trajectoryId: string;
  testsPassed: boolean;
  costUsd: number;
  normalizedCost: number;
  costPenalty: number;
  turnCount: number;
  modelCallCount: number;
  agentStepPenaltyCount: number;
  normalizedAgentStepPenaltyCount: number;
  agentStepPenalty: number;
  thinkingTokenCount: number;
  normalizedThinkingTokenCount: number;
  thinkingTokenPenalty: number;
  preferredActionShare: number;
  reward: number;
  advantage: number;
}

export interface GrpoRewardGroup extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_reward_group";
  costPenaltyWeight: number;
  agentStepPenaltyWeight: number;
  agentStepPenaltyBasis: "extra_model_calls";
  thinkingTokenPenaltyWeight: number;
  preferenceBonusWeight: number;
  meanReward: number;
  rewardStandardDeviation: number;
  hasLearningSignal: boolean;
  trajectories: GrpoTrajectoryReward[];
}

export function buildGrpoRewardGroup(args: {
  outcomes: readonly GrpoTrajectoryOutcome[];
  costPenaltyWeight?: number;
  agentStepPenaltyWeight?: number;
  thinkingTokenPenaltyWeight?: number;
  preferenceBonusWeight?: number;
}): GrpoRewardGroup {
  if (args.outcomes.length < 2) {
    throw new Error(`GRPO reward groups require at least two trajectories, got ${args.outcomes.length}`);
  }
  const costPenaltyWeight = args.costPenaltyWeight ?? DEFAULT_GRPO_COST_PENALTY_WEIGHT;
  const agentStepPenaltyWeight = args.agentStepPenaltyWeight ?? DEFAULT_GRPO_AGENT_STEP_PENALTY_WEIGHT;
  const thinkingTokenPenaltyWeight = args.thinkingTokenPenaltyWeight ?? 0;
  const preferenceBonusWeight = args.preferenceBonusWeight ?? 0;
  if (!Number.isFinite(costPenaltyWeight) || costPenaltyWeight < 0 || costPenaltyWeight >= 1) {
    throw new Error("GRPO cost penalty weight must be finite and in [0, 1)");
  }
  if (
    !Number.isFinite(agentStepPenaltyWeight) ||
    agentStepPenaltyWeight < 0 ||
    agentStepPenaltyWeight >= 1
  ) {
    throw new Error("GRPO agent step penalty weight must be finite and in [0, 1)");
  }
  if (!Number.isFinite(thinkingTokenPenaltyWeight) || thinkingTokenPenaltyWeight < 0) {
    throw new Error("GRPO thinking token penalty weight must be finite and non-negative");
  }
  if (
    !Number.isFinite(preferenceBonusWeight) ||
    preferenceBonusWeight < 0 ||
    costPenaltyWeight +
      agentStepPenaltyWeight +
      thinkingTokenPenaltyWeight +
      preferenceBonusWeight >=
      1
  ) {
    throw new Error(
      "GRPO preference bonus weight must be finite, non-negative, and sum with other reward weights to less than one",
    );
  }
  const ids = new Set<string>();
  for (const outcome of args.outcomes) {
    if (outcome.trajectoryId.length === 0) throw new Error("GRPO trajectory id must not be empty");
    if (ids.has(outcome.trajectoryId)) {
      throw new Error(`Duplicate GRPO trajectory id ${outcome.trajectoryId}`);
    }
    ids.add(outcome.trajectoryId);
    if (!Number.isFinite(outcome.costUsd) || outcome.costUsd < 0) {
      throw new Error(`GRPO trajectory ${outcome.trajectoryId} cost must be finite and non-negative`);
    }
    if (
      outcome.turnCount !== undefined &&
      (!Number.isSafeInteger(outcome.turnCount) || outcome.turnCount < 0)
    ) {
      throw new Error(
        `GRPO trajectory ${outcome.trajectoryId} turn count must be a non-negative integer`,
      );
    }
    if (
      outcome.modelCallCount !== undefined &&
      (!Number.isSafeInteger(outcome.modelCallCount) || outcome.modelCallCount < 0)
    ) {
      throw new Error(
        `GRPO trajectory ${outcome.trajectoryId} model call count must be a non-negative integer`,
      );
    }
    if (agentStepPenaltyWeight > 0 && outcome.modelCallCount === undefined) {
      throw new Error(
        `GRPO trajectory ${outcome.trajectoryId} is missing its model call count`,
      );
    }
    if (
      outcome.thinkingTokenCount !== undefined &&
      (!Number.isSafeInteger(outcome.thinkingTokenCount) || outcome.thinkingTokenCount < 0)
    ) {
      throw new Error(
        `GRPO trajectory ${outcome.trajectoryId} thinking token count must be a non-negative integer`,
      );
    }
    if (
      outcome.preferredActionShare !== undefined &&
      (!Number.isFinite(outcome.preferredActionShare) ||
        outcome.preferredActionShare < 0 ||
        outcome.preferredActionShare > 1)
    ) {
      throw new Error(
        `GRPO trajectory ${outcome.trajectoryId} preferred action share must be in [0, 1]`,
      );
    }
    if (preferenceBonusWeight > 0 && outcome.preferredActionShare === undefined) {
      throw new Error(
        `GRPO trajectory ${outcome.trajectoryId} is missing its preferred action share`,
      );
    }
  }

  // Efficiency penalties price the winning rollout's spend, never the losing
  // one's: penalizing cost on failures rewards failing cheaply, which trains
  // the policy to abandon expensive attempts on hard tasks (and makes every
  // all-fail group crown its cheapest failure). Failures are excluded from
  // the normalization scale for the same reason — an expensive failure would
  // otherwise compress the differences among the successes actually priced.
  const passed = args.outcomes.filter((outcome) => outcome.testsPassed);
  const maximumCost = Math.max(0, ...passed.map((outcome) => outcome.costUsd));
  const maximumAgentStepPenaltyCount = Math.max(
    0,
    ...passed.map((outcome) => agentStepPenaltyCount(outcome.modelCallCount ?? 0)),
  );
  const maximumThinkingTokenCount = Math.max(
    0,
    ...passed.map((outcome) => outcome.thinkingTokenCount ?? 0),
  );
  const rewarded = args.outcomes.map((outcome) => {
    const normalizedCost =
      !outcome.testsPassed || maximumCost === 0 ? 0 : outcome.costUsd / maximumCost;
    const modelCallCount = outcome.modelCallCount ?? 0;
    const extraModelCalls = agentStepPenaltyCount(modelCallCount);
    const normalizedAgentStepPenaltyCount =
      !outcome.testsPassed || maximumAgentStepPenaltyCount === 0
        ? 0
        : extraModelCalls / maximumAgentStepPenaltyCount;
    const costPenalty = costPenaltyWeight * normalizedCost;
    const agentStepPenalty = agentStepPenaltyWeight * normalizedAgentStepPenaltyCount;
    const thinkingTokenCount = outcome.thinkingTokenCount ?? 0;
    // Normalized within the group, like cost: what is being priced is thinking
    // longer than the peers that faced the same task, not an absolute budget.
    const normalizedThinkingTokenCount =
      !outcome.testsPassed || maximumThinkingTokenCount === 0
        ? 0
        : thinkingTokenCount / maximumThinkingTokenCount;
    const thinkingTokenPenalty = thinkingTokenPenaltyWeight * normalizedThinkingTokenCount;
    return {
      ...outcome,
      normalizedCost,
      costPenalty,
      turnCount: outcome.turnCount ?? 0,
      modelCallCount,
      agentStepPenaltyCount: extraModelCalls,
      normalizedAgentStepPenaltyCount,
      agentStepPenalty,
      thinkingTokenCount,
      normalizedThinkingTokenCount,
      thinkingTokenPenalty,
      preferredActionShare: outcome.preferredActionShare ?? 0,
      reward:
        (outcome.testsPassed ? 1 : 0) -
        costPenalty -
        agentStepPenalty -
        thinkingTokenPenalty +
        preferenceBonusWeight * (outcome.preferredActionShare ?? 0),
    };
  });
  const meanReward = mean(rewarded.map((outcome) => outcome.reward));
  const rewardStandardDeviation = standardDeviation(
    rewarded.map((outcome) => outcome.reward),
    meanReward,
  );
  const trajectories = rewarded.map((outcome) => ({
    ...outcome,
    advantage:
      rewardStandardDeviation === 0
        ? 0
        : (outcome.reward - meanReward) / rewardStandardDeviation,
  }));
  return {
    schemaVersion: 1,
    kind: "grpo_reward_group",
    costPenaltyWeight,
    agentStepPenaltyWeight,
    agentStepPenaltyBasis: "extra_model_calls",
    thinkingTokenPenaltyWeight,
    preferenceBonusWeight,
    meanReward,
    rewardStandardDeviation,
    hasLearningSignal: rewardStandardDeviation > 0,
    trajectories,
  };
}

function agentStepPenaltyCount(modelCallCount: number): number {
  return Math.max(0, modelCallCount - 1);
}

export function trajectoryCostUsd(
  turns: readonly {
    usage?: { cost: { total: number } } | undefined;
  }[],
): number {
  return turns.reduce((total, turn, index) => {
    const cost = turn.usage?.cost?.total;
    if (cost === undefined) return total;
    if (!Number.isFinite(cost) || cost < 0) {
      throw new Error(`Trajectory turn ${index} has invalid cost`);
    }
    return total + cost;
  }, 0);
}

function mean(values: readonly number[]): number {
  return values.reduce((total, value) => total + value, 0) / values.length;
}

function standardDeviation(values: readonly number[], average: number): number {
  const variance = mean(values.map((value) => (value - average) ** 2));
  return Math.sqrt(variance);
}

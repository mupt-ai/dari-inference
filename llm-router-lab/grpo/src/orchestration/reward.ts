import type { JsonObject } from "../types.js";

export const DEFAULT_GRPO_COST_PENALTY_WEIGHT = 0.05;

export interface GrpoTrajectoryOutcome {
  trajectoryId: string;
  testsPassed: boolean;
  costUsd: number;
  preferredActionShare?: number;
}

export interface GrpoTrajectoryReward extends JsonObject {
  trajectoryId: string;
  testsPassed: boolean;
  costUsd: number;
  normalizedCost: number;
  preferredActionShare: number;
  reward: number;
  advantage: number;
}

export interface GrpoRewardGroup extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_reward_group";
  costPenaltyWeight: number;
  preferenceBonusWeight: number;
  meanReward: number;
  rewardStandardDeviation: number;
  hasLearningSignal: boolean;
  trajectories: GrpoTrajectoryReward[];
}

export function buildGrpoRewardGroup(args: {
  outcomes: readonly GrpoTrajectoryOutcome[];
  costPenaltyWeight?: number;
  preferenceBonusWeight?: number;
}): GrpoRewardGroup {
  if (args.outcomes.length < 2) {
    throw new Error(`GRPO reward groups require at least two trajectories, got ${args.outcomes.length}`);
  }
  const costPenaltyWeight = args.costPenaltyWeight ?? DEFAULT_GRPO_COST_PENALTY_WEIGHT;
  const preferenceBonusWeight = args.preferenceBonusWeight ?? 0;
  if (!Number.isFinite(costPenaltyWeight) || costPenaltyWeight < 0 || costPenaltyWeight >= 1) {
    throw new Error("GRPO cost penalty weight must be finite and in [0, 1)");
  }
  if (
    !Number.isFinite(preferenceBonusWeight) ||
    preferenceBonusWeight < 0 ||
    costPenaltyWeight + preferenceBonusWeight >= 1
  ) {
    throw new Error(
      "GRPO preference bonus weight must be finite, non-negative, and sum with the cost penalty to less than one",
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

  const maximumCost = Math.max(...args.outcomes.map((outcome) => outcome.costUsd));
  const rewarded = args.outcomes.map((outcome) => {
    const normalizedCost = maximumCost === 0 ? 0 : outcome.costUsd / maximumCost;
    return {
      ...outcome,
      normalizedCost,
      preferredActionShare: outcome.preferredActionShare ?? 0,
      reward:
        (outcome.testsPassed ? 1 : 0) -
        costPenaltyWeight * normalizedCost +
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
    preferenceBonusWeight,
    meanReward,
    rewardStandardDeviation,
    hasLearningSignal: rewardStandardDeviation > 0,
    trajectories,
  };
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

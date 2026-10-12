import type { JsonObject } from "../types.js";

// A pass that cost the most in its group scores 0.75: enough that a cheaper
// pass clearly wins, never enough to rank below a failure.
export const GRPO_COST_PENALTY_WEIGHT = 0.25;

export interface GrpoTrajectoryOutcome {
  trajectoryId: string;
  // Verifier score in [0, 1]; pass/fail verifiers give 0 or 1.
  score: number;
  costUsd: number;
  turnCount: number;
  modelCallCount: number;
  // Mean thinking tokens per routing decision; recorded for diagnosis only.
  thinkingTokenCount: number;
}

export interface GrpoTrajectoryReward extends JsonObject {
  trajectoryId: string;
  score: number;
  costUsd: number;
  normalizedCost: number;
  costPenalty: number;
  turnCount: number;
  modelCallCount: number;
  thinkingTokenCount: number;
  reward: number;
  advantage: number;
}

export interface GrpoRewardGroup extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_reward_group";
  costPenaltyWeight: number;
  meanReward: number;
  rewardStandardDeviation: number;
  hasLearningSignal: boolean;
  trajectories: GrpoTrajectoryReward[];
}

/**
 * reward = score * (1 - 0.25 * cost / (most expensive scoring rollout's cost))
 *
 * For pass/fail verifiers that is passed - 0.25 * cost / max passing cost. Only
 * scoring rollouts are priced: penalizing cost on failures rewards failing
 * cheaply, which trains the policy to abandon expensive attempts on hard tasks
 * (and makes every all-fail group crown its cheapest failure). Advantages are
 * rewards minus the group mean, not divided by the group's spread: dividing
 * blew a group where every rollout passed, differing only in cost, up to the
 * same strength as a pass against a failure, which trained the policy to pick
 * the cheapest action everywhere.
 */
export function buildGrpoRewardGroup(outcomes: readonly GrpoTrajectoryOutcome[]): GrpoRewardGroup {
  if (outcomes.length < 2) {
    throw new Error(`GRPO reward groups require at least two trajectories, got ${outcomes.length}`);
  }
  const ids = new Set<string>();
  for (const outcome of outcomes) {
    if (outcome.trajectoryId.length === 0) throw new Error("GRPO trajectory id must not be empty");
    if (ids.has(outcome.trajectoryId)) {
      throw new Error(`Duplicate GRPO trajectory id ${outcome.trajectoryId}`);
    }
    ids.add(outcome.trajectoryId);
    if (!Number.isFinite(outcome.score) || outcome.score < 0 || outcome.score > 1) {
      throw new Error(`GRPO trajectory ${outcome.trajectoryId} score must be in [0, 1]`);
    }
    if (!Number.isFinite(outcome.costUsd) || outcome.costUsd < 0) {
      throw new Error(`GRPO trajectory ${outcome.trajectoryId} cost must be finite and non-negative`);
    }
  }

  const maximumCost = Math.max(
    0,
    ...outcomes.filter((outcome) => outcome.score > 0).map((outcome) => outcome.costUsd),
  );
  const rewarded = outcomes.map((outcome) => {
    const normalizedCost =
      outcome.score === 0 || maximumCost === 0 ? 0 : outcome.costUsd / maximumCost;
    const costPenalty = outcome.score * GRPO_COST_PENALTY_WEIGHT * normalizedCost;
    return {
      ...outcome,
      normalizedCost,
      costPenalty,
      reward: outcome.score - costPenalty,
    };
  });
  const meanReward = mean(rewarded.map((outcome) => outcome.reward));
  const rewardStandardDeviation = Math.sqrt(
    mean(rewarded.map((outcome) => (outcome.reward - meanReward) ** 2)),
  );
  return {
    schemaVersion: 1,
    kind: "grpo_reward_group",
    costPenaltyWeight: GRPO_COST_PENALTY_WEIGHT,
    meanReward,
    rewardStandardDeviation,
    hasLearningSignal: rewardStandardDeviation > 0,
    trajectories: rewarded.map((outcome) => ({
      ...outcome,
      advantage: rewardStandardDeviation === 0 ? 0 : outcome.reward - meanReward,
    })),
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

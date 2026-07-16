import type { CandidateOutcome, RouterPolicyRow } from "./router_policy_dataset.js";

export interface RouterRewardConfig {
  failureReward: number;
  passReward: number;
  costPenalty: number;
}

export interface RouterRewardOutcome extends CandidateOutcome {
  reward: number;
}

export interface RouterRewardRow extends Omit<RouterPolicyRow, "outcomes"> {
  outcomes: RouterRewardOutcome[];
}

export const V1_ROUTER_REWARD: Readonly<RouterRewardConfig> = {
  failureReward: -10,
  passReward: 1,
  costPenalty: 0.05,
};

export function candidateReward(
  outcome: CandidateOutcome,
  config: RouterRewardConfig = V1_ROUTER_REWARD,
): number {
  validateRewardConfig(config);
  if (!Number.isInteger(outcome.attempts) || outcome.attempts < 1) {
    throw new Error(`${outcome.modelId} must have at least one integer attempt`);
  }
  if (!Number.isInteger(outcome.passes) || outcome.passes < 0 || outcome.passes > outcome.attempts) {
    throw new Error(`${outcome.modelId} has invalid passes ${outcome.passes}/${outcome.attempts}`);
  }
  if (!Number.isInteger(outcome.costRung) || outcome.costRung < 1) {
    throw new Error(`${outcome.modelId} has invalid cost rung ${outcome.costRung}`);
  }
  const successReward = config.passReward - config.costPenalty * (outcome.costRung - 1);
  return (
    outcome.passes * successReward
    + (outcome.attempts - outcome.passes) * config.failureReward
  ) / outcome.attempts;
}

export function addCandidateRewards(
  row: RouterPolicyRow,
  config: RouterRewardConfig = V1_ROUTER_REWARD,
  forcedFallbackModel?: string,
): RouterRewardRow {
  if (row.outcomes.length < 2) {
    throw new Error(`${row.meta.decisionId} offers fewer than two observed actions`);
  }
  if (row.meta.referenceLabel && !row.meta.offeredModels.includes(row.meta.referenceLabel)) {
    throw new Error(`${row.meta.decisionId} reference label is not offered`);
  }
  if (row.meta.forced && forcedFallbackModel && !row.meta.offeredModels.includes(forcedFallbackModel)) {
    throw new Error(`${row.meta.decisionId} does not offer forced fallback ${forcedFallbackModel}`);
  }
  return {
    ...row,
    meta: {
      ...row.meta,
      ...(row.meta.forced && forcedFallbackModel ? { referenceLabel: forcedFallbackModel } : {}),
    },
    outcomes: row.outcomes.map((outcome) => ({
      ...outcome,
      reward: row.meta.forced && outcome.modelId === forcedFallbackModel
        ? config.passReward - config.costPenalty * (outcome.costRung - 1)
        : candidateReward(outcome, config),
    })),
  };
}

function validateRewardConfig(config: RouterRewardConfig): void {
  for (const [name, value] of Object.entries(config)) {
    if (!Number.isFinite(value)) throw new Error(`${name} must be finite`);
  }
  if (config.costPenalty < 0) throw new Error("costPenalty must be non-negative");
}

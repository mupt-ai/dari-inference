import { readFile } from "node:fs/promises";
import { join } from "node:path";

import type { RunTrajectoryResult } from "../agent/trajectoryTypes.js";
import { pathExists, writeJson } from "../storage/json.js";
import { GrpoPolicyClient } from "./policyClient.js";
import {
  parsePolicyUpdateResult,
  type GrpoPolicyUpdateDecision,
  type GrpoPolicyUpdateResult,
} from "./policyProtocol.js";
import {
  buildGrpoRewardGroup,
  type GrpoRewardGroup,
  type GrpoTrajectoryOutcome,
} from "./reward.js";
import type { GrpoTrajectoryTurnSelector } from "./turnSelector.js";

export interface GroupPolicyUpdate {
  policyVersion: number;
  rewardGroup: GrpoRewardGroup | null;
  policyUpdate: GrpoPolicyUpdateResult | null;
}

export async function updateGroupPolicy(args: {
  outDir: string;
  groupId: string;
  selectors: readonly GrpoTrajectoryTurnSelector[];
  outcomes: readonly GrpoTrajectoryOutcome[];
  policyClient: GrpoPolicyClient;
  updatePolicy: boolean;
  agentStepPenaltyWeight?: number;
  thinkingTokenPenaltyWeight?: number;
  preferenceBonusWeight?: number;
}): Promise<GroupPolicyUpdate> {
  const policyVersion = sharedPolicyVersion(args.selectors);
  if (!args.updatePolicy) {
    return { policyVersion, rewardGroup: null, policyUpdate: null };
  }

  const rewardGroup = buildGrpoRewardGroup({
    outcomes: args.outcomes,
    ...(args.agentStepPenaltyWeight === undefined
      ? {}
      : { agentStepPenaltyWeight: args.agentStepPenaltyWeight }),
    ...(args.thinkingTokenPenaltyWeight === undefined
      ? {}
      : { thinkingTokenPenaltyWeight: args.thinkingTokenPenaltyWeight }),
    ...(args.preferenceBonusWeight === undefined
      ? {}
      : { preferenceBonusWeight: args.preferenceBonusWeight }),
  });
  const decisions = buildPolicyUpdateDecisions(args.selectors, rewardGroup);
  await writeJson(join(args.outDir, "policy-update-request.json"), {
    schemaVersion: 1,
    kind: "grpo_policy_update_request",
    updateId: args.groupId,
    policyVersion,
    decisions,
  });
  const policyUpdate = rewardGroup.hasLearningSignal
    ? await recoverGrpoPolicyUpdate({
        outDir: args.outDir,
        groupId: args.groupId,
        policyVersion,
        decisions,
        policyClient: args.policyClient,
      })
    : null;
  return { policyVersion, rewardGroup, policyUpdate };
}

function sharedPolicyVersion(selectors: readonly GrpoTrajectoryTurnSelector[]): number {
  const versions = new Set(selectors.map((selector) => selector.expectedPolicyVersion()));
  if (versions.size !== 1) {
    throw new Error(`GRPO group mixed policy versions: ${[...versions].join(", ")}`);
  }
  return [...versions][0] as number;
}

function buildPolicyUpdateDecisions(
  selectors: readonly GrpoTrajectoryTurnSelector[],
  rewardGroup: GrpoRewardGroup,
): GrpoPolicyUpdateDecision[] {
  const rewardByTrajectory = new Map(
    rewardGroup.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]),
  );
  return selectors.flatMap((selector) => {
    const firstDecision = selector.decisions[0];
    if (firstDecision === undefined) {
      throw new Error("GRPO trajectory completed without a routing decision");
    }
    const reward = rewardByTrajectory.get(firstDecision.trajectoryId);
    if (reward === undefined) {
      throw new Error(`Missing GRPO reward for ${firstDecision.trajectoryId}`);
    }
    const weight = 1 / selector.decisions.length;
    return selector.decisions.map((decision) => ({
      messages: decision.anonymousState.policyPrompt.messages,
      actions: decision.anonymousState.policyPrompt.actions,
      leaseTurns: decision.anonymousState.policyPrompt.leaseTurns ?? [],
      completionTokenIds: decision.sample.completionTokenIds,
      oldTokenLogprobs: decision.sample.tokenLogprobs,
      thinkingTokenCount: decision.sample.thinkingTokenCount ?? 0,
      // Decisions recorded before the budget-exhaustion protocol carry no
      // forced-suffix count. The server requires a thinking segment to end in
      // a forced closer, so legacy thinking samples count their natural
      // closer as the forced token; masking that one token from the loss is
      // the cost of replaying them at all.
      forcedThinkingSuffixTokenCount:
        decision.sample.forcedThinkingSuffixTokenCount ??
        Math.min(1, decision.sample.thinkingTokenCount ?? 0),
      advantage: reward.advantage,
      weight,
    }));
  });
}

export async function recoverGrpoPolicyUpdate(args: {
  outDir: string;
  groupId: string;
  policyVersion: number;
  decisions: GrpoPolicyUpdateDecision[];
  policyClient: GrpoPolicyClient;
}): Promise<GrpoPolicyUpdateResult> {
  const receiptPath = join(args.outDir, "policy-update-result.json");
  if (await pathExists(receiptPath)) {
    const receipt = JSON.parse(await readFile(receiptPath, "utf8")) as {
      schemaVersion: number;
      kind: string;
      updateId: string;
      result: unknown;
    };
    if (
      receipt.schemaVersion !== 1 ||
      receipt.kind !== "grpo_policy_update_receipt" ||
      receipt.updateId !== args.groupId
    ) {
      throw new Error(`Invalid GRPO policy update receipt: ${receiptPath}`);
    }
    return checkedPolicyUpdateResult(receipt.result, args);
  }

  const health = await args.policyClient.health();
  const result = health.lastAppliedUpdate?.updateId === args.groupId
    ? checkedPolicyUpdateResult(health.lastAppliedUpdate.result, args)
    : await applyPolicyUpdate(args, health.policyVersion);
  await writeJson(receiptPath, {
    schemaVersion: 1,
    kind: "grpo_policy_update_receipt",
    updateId: args.groupId,
    result,
  });
  return result;
}

async function applyPolicyUpdate(
  args: {
    groupId: string;
    policyVersion: number;
    decisions: GrpoPolicyUpdateDecision[];
    policyClient: GrpoPolicyClient;
  },
  serverPolicyVersion: number,
): Promise<GrpoPolicyUpdateResult> {
  if (serverPolicyVersion !== args.policyVersion) {
    throw new Error(
      `Cannot recover GRPO update ${args.groupId}: recorded policy version is ` +
        `${args.policyVersion}, server is ${serverPolicyVersion}`,
    );
  }
  return checkedPolicyUpdateResult(
    await args.policyClient.update({
      updateId: args.groupId,
      policyVersion: args.policyVersion,
      decisions: args.decisions,
    }),
    args,
  );
}

function checkedPolicyUpdateResult(
  value: unknown,
  expected: { groupId: string; policyVersion: number },
): GrpoPolicyUpdateResult {
  const result = parsePolicyUpdateResult(
    value,
    `GRPO policy update ${expected.groupId}`,
  );
  if (
    result.previousPolicyVersion !== expected.policyVersion ||
    result.policyVersion !== expected.policyVersion + 1
  ) {
    throw new Error(
      `GRPO policy update ${expected.groupId} returned version ` +
        `${result.previousPolicyVersion} -> ${result.policyVersion}, expected ` +
        `${expected.policyVersion} -> ${expected.policyVersion + 1}`,
    );
  }
  return result;
}

export async function assertResumePolicyVersion(
  policyClient: GrpoPolicyClient,
  selectors: readonly GrpoTrajectoryTurnSelector[],
  existingResults: readonly (RunTrajectoryResult | undefined)[],
): Promise<void> {
  if (existingResults.every((result) => result !== undefined)) return;
  const existingVersions = new Set(
    selectors
      .filter((_, index) => existingResults[index] !== undefined)
      .map((selector) => selector.expectedPolicyVersion()),
  );
  if (existingVersions.size > 1) {
    throw new Error(
      `GRPO partial group has mixed recorded policy versions: ${[...existingVersions].join(", ")}`,
    );
  }
  const expected = [...existingVersions][0];
  if (expected === undefined) return;
  const health = await policyClient.health();
  if (health.policyVersion !== expected) {
    throw new Error(
      `Cannot resume GRPO group: recorded policy version is ${expected}, ` +
        `server is ${health.policyVersion}`,
    );
  }
}

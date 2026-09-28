import { readFile } from "node:fs/promises";
import { join } from "node:path";

import { pathExists, writeJson } from "../storage/json.js";
import { GrpoPolicyClient } from "./policyClient.js";
import {
  parsePolicyUpdateResult,
  type GrpoPolicyUpdateDecision,
  type GrpoPolicyUpdateResult,
} from "./policyProtocol.js";
import type { GrpoRewardGroup } from "./reward.js";
import type { GrpoTrajectoryTurnSelector } from "./turnSelector.js";

// An update decision tagged with the policy version that sampled it and its
// trajectory, so the scheduler can drop decisions that fell too far behind and
// re-spread each trajectory's weight over the ones it keeps.
export interface VersionedUpdateDecision extends GrpoPolicyUpdateDecision {
  policyVersion: number;
  trajectoryId: string;
}

export function buildPolicyUpdateDecisions(
  selectors: readonly GrpoTrajectoryTurnSelector[],
  rewardGroup: GrpoRewardGroup,
): VersionedUpdateDecision[] {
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
      leaseTurns: decision.anonymousState.policyPrompt.leaseTurns,
      completionTokenIds: decision.sample.completionTokenIds,
      oldTokenLogprobs: decision.sample.tokenLogprobs,
      thinkingTokenCount: decision.sample.thinkingTokenCount,
      forcedThinkingSuffixTokenCount: decision.sample.forcedThinkingSuffixTokenCount,
      advantage: reward.advantage,
      weight,
      policyVersion: decision.sample.policyVersion,
      trajectoryId: decision.trajectoryId,
    }));
  });
}

// Applies one policy update exactly once. The request is written before it is
// sent, so a crash between the server applying it and the receipt landing is
// recovered from the server's lastAppliedUpdate on resume.
export async function recoverGrpoPolicyUpdate(args: {
  outDir: string;
  updateId: string;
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
      receipt.updateId !== args.updateId
    ) {
      throw new Error(`Invalid GRPO policy update receipt: ${receiptPath}`);
    }
    return checkedPolicyUpdateResult(receipt.result, args);
  }

  await writeJson(join(args.outDir, "policy-update-request.json"), {
    schemaVersion: 1,
    kind: "grpo_policy_update_request",
    updateId: args.updateId,
    policyVersion: args.policyVersion,
    decisions: args.decisions,
  });
  const health = await args.policyClient.health();
  const result = health.lastAppliedUpdate?.updateId === args.updateId
    ? checkedPolicyUpdateResult(health.lastAppliedUpdate.result, args)
    : await applyPolicyUpdate(args, health.policyVersion);
  await writeJson(receiptPath, {
    schemaVersion: 1,
    kind: "grpo_policy_update_receipt",
    updateId: args.updateId,
    result,
  });
  return result;
}

async function applyPolicyUpdate(
  args: {
    updateId: string;
    policyVersion: number;
    decisions: GrpoPolicyUpdateDecision[];
    policyClient: GrpoPolicyClient;
  },
  serverPolicyVersion: number,
): Promise<GrpoPolicyUpdateResult> {
  if (serverPolicyVersion !== args.policyVersion) {
    throw new Error(
      `Cannot recover GRPO update ${args.updateId}: recorded policy version is ` +
        `${args.policyVersion}, server is ${serverPolicyVersion}`,
    );
  }
  return checkedPolicyUpdateResult(
    await args.policyClient.update({
      updateId: args.updateId,
      policyVersion: args.policyVersion,
      decisions: args.decisions,
    }),
    args,
  );
}

function checkedPolicyUpdateResult(
  value: unknown,
  expected: { updateId: string; policyVersion: number },
): GrpoPolicyUpdateResult {
  const result = parsePolicyUpdateResult(
    value,
    `GRPO policy update ${expected.updateId}`,
  );
  if (
    result.previousPolicyVersion !== expected.policyVersion ||
    result.policyVersion !== expected.policyVersion + 1
  ) {
    throw new Error(
      `GRPO policy update ${expected.updateId} returned version ` +
        `${result.previousPolicyVersion} -> ${result.policyVersion}, expected ` +
        `${expected.policyVersion} -> ${expected.policyVersion + 1}`,
    );
  }
  return result;
}

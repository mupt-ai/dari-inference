import { describe, expect, it } from "vitest";
import type { RouterPolicyRow } from "./router_policy_dataset.js";
import { addCandidateRewards, candidateReward, V1_ROUTER_REWARD } from "./router_reward_dataset.js";

const outcome = {
  modelId: "provider/model:high",
  costRung: 3,
  attempts: 3,
  passes: 2,
  passRate: 2 / 3,
};

describe("candidateReward", () => {
  it("averages the literal v1 pass and failure rewards across official attempts", () => {
    expect(candidateReward(outcome)).toBeCloseTo((0.9 + 0.9 - 10) / 3);
  });

  it("keeps the literal v1 reward constants", () => {
    expect(V1_ROUTER_REWARD).toEqual({ failureReward: -10, passReward: 1, costPenalty: 0.05 });
  });

  it("rejects malformed outcome counts", () => {
    expect(() => candidateReward({ ...outcome, passes: 4 })).toThrow("invalid passes");
  });
});

describe("addCandidateRewards", () => {
  it("preserves the policy row and adds one scalar reward per offered action", () => {
    const row: RouterPolicyRow = {
      messages: [{ role: "system", content: "route" }, { role: "user", content: "trace" }],
      outcomes: [
        { modelId: "a/cheap:off", costRung: 1, attempts: 1, passes: 0, passRate: 0 },
        { modelId: "b/strong:off", costRung: 2, attempts: 1, passes: 1, passRate: 1 },
      ],
      meta: {
        decisionId: "task--turn-001",
        taskId: "task",
        turn: 1,
        offeredModels: ["a/cheap:off", "b/strong:off"],
        referenceLabel: "b/strong:off",
        variant: "full",
        evalMetrics: ["bench"],
        hard: true,
        forced: false,
        promptChars: 10,
      },
    };
    expect(addCandidateRewards(row).outcomes.map((item) => item.reward)).toEqual([-10, 0.95]);
  });

  it("makes the configured strongest model the positive target on all-failed rows", () => {
    const row: RouterPolicyRow = {
      messages: [{ role: "system", content: "route" }, { role: "user", content: "trace" }],
      outcomes: [
        { modelId: "a/cheap:off", costRung: 1, attempts: 1, passes: 0, passRate: 0 },
        { modelId: "b/strong:off", costRung: 2, attempts: 1, passes: 0, passRate: 0 },
      ],
      meta: {
        decisionId: "task--turn-001",
        taskId: "task",
        turn: 1,
        offeredModels: ["a/cheap:off", "b/strong:off"],
        variant: "full",
        evalMetrics: ["bench"],
        hard: false,
        forced: true,
        promptChars: 10,
      },
    };
    const rewarded = addCandidateRewards(row, V1_ROUTER_REWARD, "b/strong:off");
    expect(rewarded.outcomes.map((item) => item.reward)).toEqual([-10, 0.95]);
    expect(rewarded.meta.referenceLabel).toBe("b/strong:off");
  });
});

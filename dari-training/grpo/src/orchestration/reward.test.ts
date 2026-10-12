import { describe, expect, it } from "vitest";

import { buildGrpoRewardGroup, trajectoryCostUsd, type GrpoTrajectoryOutcome } from "./reward.js";

function outcome(trajectoryId: string, passed: boolean | number, costUsd: number): GrpoTrajectoryOutcome {
  const score = typeof passed === "number" ? passed : passed ? 1 : 0;
  return { trajectoryId, score, costUsd, turnCount: 10, modelCallCount: 10, thinkingTokenCount: 0 };
}

describe("GRPO trajectory rewards", () => {
  it("scales the cost penalty to passing spend only", () => {
    const group = buildGrpoRewardGroup([
      outcome("huge-failure", false, 100),
      outcome("cheap-success", true, 2),
      outcome("pricey-success", true, 4),
    ]);
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    // A $100 failure must not set the scale: the priciest PASS normalizes to
    // 1, keeping the full penalty spread between the successes.
    expect(byId.get("pricey-success")?.reward).toBeCloseTo(0.75);
    expect(byId.get("cheap-success")?.reward).toBeCloseTo(0.875);
    expect(byId.get("huge-failure")?.reward).toBe(0);
  });

  it("keeps every success above every failure and failures cost-blind", () => {
    const group = buildGrpoRewardGroup([
      outcome("cheap-failure", false, 1),
      outcome("expensive-failure", false, 10),
      outcome("cheap-success", true, 2),
      outcome("expensive-success", true, 10),
    ]);
    const rewards = new Map(
      group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory.reward]),
    );

    expect(rewards.get("expensive-success")).toBeGreaterThan(rewards.get("cheap-failure")!);
    expect(rewards.get("cheap-success")).toBeGreaterThan(rewards.get("expensive-success")!);
    expect(rewards.get("cheap-failure")).toBe(rewards.get("expensive-failure"));
    expect(group.hasLearningSignal).toBe(true);
    expect(group.trajectories.reduce((total, trajectory) => total + trajectory.advantage, 0))
      .toBeCloseTo(0);
  });

  it("scales partial scores and their cost penalty together", () => {
    const group = buildGrpoRewardGroup([
      outcome("half", 0.5, 4),
      outcome("full", 1, 2),
      outcome("zero", 0, 100),
    ]);
    const rewards = new Map(
      group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory.reward]),
    );

    // The $4 half-credit rollout sets the scale and pays half the penalty.
    expect(rewards.get("half")).toBeCloseTo(0.5 * (1 - 0.25));
    expect(rewards.get("full")).toBeCloseTo(1 - 0.25 * 0.5);
    expect(rewards.get("zero")).toBe(0);
    expect(() => buildGrpoRewardGroup([outcome("one", 1.5, 1), outcome("two", 0, 1)])).toThrow(
      "score must be in [0, 1]",
    );
  });

  it("keeps cost-only differences small next to pass/fail differences", () => {
    const allPass = buildGrpoRewardGroup([
      outcome("cheap-pass", true, 1),
      outcome("pricey-pass", true, 10),
    ]);
    const mixed = buildGrpoRewardGroup([
      outcome("pass", true, 1),
      outcome("fail", false, 1),
    ]);
    const spread = (group: ReturnType<typeof buildGrpoRewardGroup>) =>
      Math.max(...group.trajectories.map((t) => t.advantage)) -
      Math.min(...group.trajectories.map((t) => t.advantage));

    expect(spread(allPass)).toBeCloseTo(0.25 * 0.9);
    // The only pass is also the priciest one, so it keeps 0.75 of its point.
    expect(spread(mixed)).toBeCloseTo(0.75);
  });

  it("records a zero-advantage group rather than inventing signal", () => {
    const group = buildGrpoRewardGroup([outcome("one", false, 0), outcome("two", false, 0)]);

    expect(group.hasLearningSignal).toBe(false);
    expect(group.trajectories.map((trajectory) => trajectory.advantage)).toEqual([0, 0]);
  });

  it("sums recorded provider costs and rejects invalid values", () => {
    expect(
      trajectoryCostUsd([
        { usage: { cost: { total: 0.25 } } },
        {},
        { usage: { cost: { total: 0.75 } } },
      ]),
    ).toBe(1);
    expect(() => trajectoryCostUsd([{ usage: { cost: { total: -1 } } }])).toThrow("invalid cost");
  });

  it("rejects invalid groups before producing training signal", () => {
    expect(() => buildGrpoRewardGroup([outcome("only", true, 1)])).toThrow(
      "at least two trajectories",
    );
    expect(() => buildGrpoRewardGroup([outcome("", true, 1), outcome("two", false, 1)])).toThrow(
      "id must not be empty",
    );
    expect(() => buildGrpoRewardGroup([outcome("same", true, 1), outcome("same", false, 1)]))
      .toThrow("Duplicate GRPO trajectory id");
    expect(() =>
      buildGrpoRewardGroup([outcome("one", true, Number.NaN), outcome("two", false, 1)]),
    ).toThrow("cost must be finite");
  });
});

import { describe, expect, it } from "vitest";

import { buildGrpoRewardGroup, trajectoryCostUsd } from "./reward.js";

describe("GRPO trajectory rewards", () => {
  it("keeps every successful trajectory above every failed trajectory", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        { trajectoryId: "cheap-failure", testsPassed: false, costUsd: 1 },
        { trajectoryId: "expensive-failure", testsPassed: false, costUsd: 10 },
        { trajectoryId: "cheap-success", testsPassed: true, costUsd: 2 },
        { trajectoryId: "expensive-success", testsPassed: true, costUsd: 10 },
      ],
    });
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    expect(byId.get("expensive-success")?.reward).toBeGreaterThan(
      byId.get("cheap-failure")?.reward ?? Number.POSITIVE_INFINITY,
    );
    expect(byId.get("cheap-success")?.reward).toBeGreaterThan(
      byId.get("expensive-success")?.reward ?? Number.POSITIVE_INFINITY,
    );
    expect(byId.get("cheap-failure")?.reward).toBeGreaterThan(
      byId.get("expensive-failure")?.reward ?? Number.POSITIVE_INFINITY,
    );
    expect(group.hasLearningSignal).toBe(true);
    expect(group.trajectories.reduce((total, trajectory) => total + trajectory.advantage, 0)).toBeCloseTo(0);
  });

  it("records a zero-advantage group rather than inventing signal", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        { trajectoryId: "one", testsPassed: false, costUsd: 0 },
        { trajectoryId: "two", testsPassed: false, costUsd: 0 },
      ],
    });

    expect(group.hasLearningSignal).toBe(false);
    expect(group.trajectories.map((trajectory) => trajectory.advantage)).toEqual([0, 0]);
  });

  it("can favor preferred actions without violating pass-first ordering", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        {
          trajectoryId: "preferred-failure",
          testsPassed: false,
          costUsd: 0,
          preferredActionShare: 1,
        },
        {
          trajectoryId: "unpreferred-success",
          testsPassed: true,
          costUsd: 10,
          preferredActionShare: 0,
        },
        {
          trajectoryId: "preferred-success",
          testsPassed: true,
          costUsd: 10,
          preferredActionShare: 1,
        },
      ],
      preferenceBonusWeight: 0.15,
    });
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    expect(byId.get("unpreferred-success")?.reward).toBeGreaterThan(
      byId.get("preferred-failure")?.reward ?? Number.POSITIVE_INFINITY,
    );
    expect(byId.get("preferred-success")?.reward).toBeGreaterThan(
      byId.get("unpreferred-success")?.reward ?? Number.POSITIVE_INFINITY,
    );
    expect(group.preferenceBonusWeight).toBe(0.15);
  });

  it("sums recorded provider costs and rejects invalid values", () => {
    expect(
      trajectoryCostUsd([
        { usage: { cost: { total: 0.25 } } },
        {},
        { usage: { cost: { total: 0.75 } } },
      ]),
    ).toBe(1);
    expect(() => trajectoryCostUsd([{ usage: { cost: { total: -1 } } }])).toThrow(
      "invalid cost",
    );
  });

  it("rejects invalid group inputs before producing training signal", () => {
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [{ trajectoryId: "only", testsPassed: true, costUsd: 1 }],
      }),
    ).toThrow("at least two trajectories");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "one", testsPassed: true, costUsd: 1 },
          { trajectoryId: "two", testsPassed: false, costUsd: 1 },
        ],
        costPenaltyWeight: 1,
      }),
    ).toThrow("cost penalty weight");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "", testsPassed: true, costUsd: 1 },
          { trajectoryId: "two", testsPassed: false, costUsd: 1 },
        ],
      }),
    ).toThrow("id must not be empty");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "same", testsPassed: true, costUsd: 1 },
          { trajectoryId: "same", testsPassed: false, costUsd: 1 },
        ],
      }),
    ).toThrow("Duplicate GRPO trajectory id");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "one", testsPassed: true, costUsd: Number.NaN },
          { trajectoryId: "two", testsPassed: false, costUsd: 1 },
        ],
      }),
    ).toThrow("cost must be finite");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "one", testsPassed: true, costUsd: 1 },
          { trajectoryId: "two", testsPassed: false, costUsd: 1 },
        ],
        preferenceBonusWeight: 0.95,
      }),
    ).toThrow("preference bonus weight");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "one", testsPassed: true, costUsd: 1 },
          { trajectoryId: "two", testsPassed: false, costUsd: 1 },
        ],
        preferenceBonusWeight: 0.15,
      }),
    ).toThrow("missing its preferred action share");
  });
});

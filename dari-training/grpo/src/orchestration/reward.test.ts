import { describe, expect, it } from "vitest";

import { buildGrpoRewardGroup, trajectoryCostUsd } from "./reward.js";

describe("GRPO trajectory rewards", () => {
  it("keeps zero agent-step penalty reward-equivalent to the existing cost-only reward", () => {
    const outcomes = [
      { trajectoryId: "short-success", testsPassed: true, costUsd: 1, modelCallCount: 1 },
      { trajectoryId: "long-success", testsPassed: true, costUsd: 2, modelCallCount: 40 },
      { trajectoryId: "failure", testsPassed: false, costUsd: 1, modelCallCount: 20 },
    ];
    const withoutStepPenalty = buildGrpoRewardGroup({ outcomes });
    const withZeroStepPenalty = buildGrpoRewardGroup({
      outcomes,
      agentStepPenaltyWeight: 0,
    });

    expect(withZeroStepPenalty.agentStepPenaltyWeight).toBe(0);
    expect(withZeroStepPenalty.agentStepPenaltyBasis).toBe("extra_model_calls");
    expect(withZeroStepPenalty.trajectories.map((trajectory) => trajectory.reward)).toEqual(
      withoutStepPenalty.trajectories.map((trajectory) => trajectory.reward),
    );
    expect(withZeroStepPenalty.trajectories.map((trajectory) => trajectory.advantage)).toEqual(
      withoutStepPenalty.trajectories.map((trajectory) => trajectory.advantage),
    );
    expect(withZeroStepPenalty.trajectories.map((trajectory) => trajectory.agentStepPenalty)).toEqual([
      0,
      0,
      0,
    ]);
  });

  it("applies a positive agent-step penalty to longer successful trajectories", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        {
          trajectoryId: "single-call-success",
          testsPassed: true,
          costUsd: 1,
          turnCount: 1,
          modelCallCount: 1,
        },
        {
          trajectoryId: "long-success",
          testsPassed: true,
          costUsd: 1,
          turnCount: 10,
          modelCallCount: 10,
        },
      ],
      agentStepPenaltyWeight: 0.2,
    });
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    expect(byId.get("single-call-success")?.turnCount).toBe(1);
    expect(byId.get("single-call-success")?.modelCallCount).toBe(1);
    expect(byId.get("single-call-success")?.agentStepPenaltyCount).toBe(0);
    expect(byId.get("single-call-success")?.normalizedAgentStepPenaltyCount).toBe(0);
    expect(byId.get("single-call-success")?.agentStepPenalty).toBe(0);
    expect(byId.get("long-success")?.turnCount).toBe(10);
    expect(byId.get("long-success")?.modelCallCount).toBe(10);
    expect(byId.get("long-success")?.agentStepPenaltyCount).toBe(9);
    expect(byId.get("long-success")?.normalizedAgentStepPenaltyCount).toBe(1);
    expect(byId.get("long-success")?.agentStepPenalty).toBeCloseTo(0.2);
    expect(byId.get("long-success")?.reward).toBeLessThan(
      byId.get("single-call-success")?.reward ?? Number.NEGATIVE_INFINITY,
    );
  });

  it("keeps failed trajectories below successful short trajectories with agent-step penalty enabled", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        { trajectoryId: "cheap-failure", testsPassed: false, costUsd: 0, modelCallCount: 1 },
        { trajectoryId: "short-success", testsPassed: true, costUsd: 0, modelCallCount: 1 },
        { trajectoryId: "long-success", testsPassed: true, costUsd: 0, modelCallCount: 20 },
      ],
      agentStepPenaltyWeight: 0.25,
    });
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    expect(byId.get("cheap-failure")?.reward).toBeLessThan(
      byId.get("short-success")?.reward ?? Number.NEGATIVE_INFINITY,
    );
    expect(byId.get("long-success")?.reward).toBeGreaterThan(
      byId.get("cheap-failure")?.reward ?? Number.POSITIVE_INFINITY,
    );
  });

  it("scales penalties to passing spend only", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        { trajectoryId: "huge-failure", testsPassed: false, costUsd: 100 },
        { trajectoryId: "cheap-success", testsPassed: true, costUsd: 2 },
        { trajectoryId: "pricey-success", testsPassed: true, costUsd: 4 },
      ],
      costPenaltyWeight: 0.05,
    });
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    // A $100 failure must not set the scale: the priciest PASS normalizes to
    // 1, keeping the full penalty spread between the successes.
    expect(byId.get("pricey-success")?.normalizedCost).toBe(1);
    expect(byId.get("cheap-success")?.normalizedCost).toBe(0.5);
    expect(byId.get("huge-failure")?.normalizedCost).toBe(0);
    expect(byId.get("huge-failure")?.costPenalty).toBe(0);
  });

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
    // Failures are cost-blind: pricing a losing rollout's spend rewards
    // failing cheaply, which trains abandoning expensive attempts.
    expect(byId.get("cheap-failure")?.reward).toBe(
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

  it("prices thinking length without letting it outrank a passing test", () => {
    const group = buildGrpoRewardGroup({
      outcomes: [
        {
          trajectoryId: "terse-success",
          testsPassed: true,
          costUsd: 1,
          thinkingTokenCount: 40,
        },
        {
          trajectoryId: "verbose-success",
          testsPassed: true,
          costUsd: 1,
          thinkingTokenCount: 800,
        },
        {
          trajectoryId: "terse-failure",
          testsPassed: false,
          costUsd: 1,
          thinkingTokenCount: 40,
        },
      ],
      thinkingTokenPenaltyWeight: 0.1,
    });
    const byId = new Map(group.trajectories.map((trajectory) => [trajectory.trajectoryId, trajectory]));

    expect(group.thinkingTokenPenaltyWeight).toBe(0.1);
    expect(byId.get("verbose-success")?.normalizedThinkingTokenCount).toBe(1);
    expect(byId.get("verbose-success")?.thinkingTokenPenalty).toBeCloseTo(0.1, 10);
    expect(byId.get("terse-success")?.thinkingTokenPenalty).toBeCloseTo(0.005, 10);
    expect(byId.get("terse-success")?.reward).toBeGreaterThan(
      byId.get("verbose-success")?.reward ?? Number.POSITIVE_INFINITY,
    );
    expect(byId.get("verbose-success")?.reward).toBeGreaterThan(
      byId.get("terse-failure")?.reward ?? Number.POSITIVE_INFINITY,
    );
  });

  it("leaves rewards untouched when no thinking penalty is configured", () => {
    const outcomes = [
      { trajectoryId: "a", testsPassed: true, costUsd: 1, thinkingTokenCount: 800 },
      { trajectoryId: "b", testsPassed: false, costUsd: 1, thinkingTokenCount: 0 },
    ];

    expect(buildGrpoRewardGroup({ outcomes }).trajectories.map((t) => t.reward)).toEqual(
      buildGrpoRewardGroup({
        outcomes: outcomes.map(({ thinkingTokenCount, ...rest }) => rest),
      }).trajectories.map((t) => t.reward),
    );
  });

  it("refuses reward weights that could outrank a passing test", () => {
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "a", testsPassed: true, costUsd: 1, thinkingTokenCount: 10 },
          { trajectoryId: "b", testsPassed: false, costUsd: 1, thinkingTokenCount: 10 },
        ],
        costPenaltyWeight: 0.5,
        agentStepPenaltyWeight: 0.3,
        thinkingTokenPenaltyWeight: 0.3,
      }),
    ).toThrow("sum with other reward weights to less than one");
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
        agentStepPenaltyWeight: 1,
      }),
    ).toThrow("agent step penalty weight");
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
        agentStepPenaltyWeight: 0.95,
      }),
    ).toThrow("sum with other reward weights");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "one", testsPassed: true, costUsd: 1 },
          { trajectoryId: "two", testsPassed: false, costUsd: 1, modelCallCount: -1 },
        ],
      }),
    ).toThrow("model call count");
    expect(() =>
      buildGrpoRewardGroup({
        outcomes: [
          { trajectoryId: "one", testsPassed: true, costUsd: 1 },
          { trajectoryId: "two", testsPassed: false, costUsd: 1 },
        ],
        agentStepPenaltyWeight: 0.005,
      }),
    ).toThrow("missing its model call count");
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

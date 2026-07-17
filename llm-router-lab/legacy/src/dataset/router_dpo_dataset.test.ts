import { describe, expect, it } from "vitest";
import { buildDpoRow, buildPreferences, smoothedReliability } from "./router_dpo_dataset.js";
import type { CandidateOutcome, RouterPolicyRow } from "./router_policy_dataset.js";

const outcome = (modelId: string, costRung: number, attempts: number, passes: number): CandidateOutcome => ({
  modelId,
  costRung,
  attempts,
  passes,
  passRate: passes / attempts,
});

describe("smoothedReliability", () => {
  it("discounts a one-off pass relative to three independent passes", () => {
    expect(smoothedReliability(outcome("fable", 5, 1, 1))).toBeCloseTo(2 / 3);
    expect(smoothedReliability(outcome("glm", 3, 3, 3))).toBeCloseTo(4 / 5);
  });
});

describe("buildPreferences", () => {
  it("always prefers an observed passer over a cheaper failure", () => {
    const preferences = buildPreferences([outcome("cheap", 1, 3, 0), outcome("expensive", 5, 1, 1)]);
    expect(preferences).toHaveLength(1);
    expect(preferences[0]).toMatchObject({
      chosenModelId: "expensive",
      rejectedModelId: "cheap",
      reason: "pass_over_fail",
      weight: 1,
    });
  });

  it("prefers reliability before cost among candidates with observed passes", () => {
    const preferences = buildPreferences([outcome("cheap", 1, 3, 1), outcome("reliable", 5, 3, 3)]);
    expect(preferences[0]).toMatchObject({ chosenModelId: "reliable", rejectedModelId: "cheap", reason: "reliability" });
  });

  it("prefers the cheaper candidate when reliability is equal", () => {
    const preferences = buildPreferences([outcome("cheap", 2, 3, 3), outcome("expensive", 5, 3, 3)]);
    expect(preferences[0]).toMatchObject({ chosenModelId: "cheap", rejectedModelId: "expensive", reason: "cheaper_passer" });
  });

  it("normalizes normal decisions to one and downweights all-failed decisions", () => {
    const passing = buildPreferences([
      outcome("a", 1, 3, 0),
      outcome("b", 2, 3, 2),
      outcome("c", 3, 3, 3),
    ]);
    const allFailed = buildPreferences([
      outcome("a", 1, 3, 0),
      outcome("b", 2, 3, 0),
      outcome("c", 3, 1, 0),
    ]);
    expect(passing.reduce((sum, preference) => sum + preference.weight, 0)).toBeCloseTo(1);
    expect(allFailed.reduce((sum, preference) => sum + preference.weight, 0)).toBeCloseTo(0.05);
    expect(allFailed.every((preference) => preference.reason === "all_failed_cost")).toBe(true);
  });

  it("handles reversed winner order and candidates with no preference", () => {
    expect(buildPreferences([outcome("pass", 5, 1, 1), outcome("fail", 1, 3, 0)])[0]).toMatchObject({
      chosenModelId: "pass",
      reason: "pass_over_fail",
    });
    expect(buildPreferences([outcome("reliable", 5, 3, 3), outcome("less", 1, 3, 1)])[0]).toMatchObject({
      chosenModelId: "reliable",
      reason: "reliability",
    });
    expect(buildPreferences([outcome("expensive", 5, 3, 3), outcome("cheap", 1, 3, 3)])[0]).toMatchObject({
      chosenModelId: "cheap",
      reason: "cheaper_passer",
    });
    expect(buildPreferences([outcome("a", 1, 3, 0), outcome("b", 1, 3, 0)])).toEqual([]);
  });
});

describe("buildDpoRow", () => {
  const row = (outcomes: CandidateOutcome[]): RouterPolicyRow => ({
    messages: [
      { role: "system", content: "route" },
      { role: "user", content: "trace" },
    ],
    outcomes,
    meta: {
      decisionId: "task--turn-001",
      taskId: "task",
      turn: 1,
      offeredModels: outcomes.map((candidate) => candidate.modelId),
      referenceLabel: outcomes[0]?.modelId ?? "none",
      variant: "full",
      evalMetrics: [],
      hard: false,
      forced: false,
      promptChars: 5,
    },
  });

  it("attaches preferences and rejects rows without a comparable pair", () => {
    const comparable = row([outcome("a", 1, 1, 1), outcome("b", 2, 1, 0)]);
    expect(buildDpoRow(comparable)).toMatchObject({ preferences: [expect.objectContaining({ chosenModelId: "a" })] });

    expect(() => buildDpoRow(row([outcome("a", 1, 1, 0), outcome("b", 1, 1, 0)]))).toThrow(
      "No comparable candidate outcomes for task--turn-001",
    );
  });
});

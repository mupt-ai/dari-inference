import { describe, expect, it } from "vitest";
import type { Message } from "@earendil-works/pi-ai";
import { createRng } from "../utils/random.js";
import {
  buildPolicyRowsForDecision,
  candidateOutcomes,
  samplePolicyOfferedVariants,
  type RouterPolicyDecision,
} from "./router_policy_dataset.js";
import type { RouterDatasetDecision } from "./router_sft_dataset.js";

const models = ["a/cheap:off", "b/mid:off", "c/strong:off"];
const sourceDecision: RouterDatasetDecision = {
  decisionId: "task-1--turn-002",
  taskId: "task-1",
  turn: 2,
  contextPath: "contexts/baseline/turn-002.json.gz",
  candidates: [
    { model: { provider: "a", model: "cheap", thinkingLevel: "off" }, pathId: "cheap-branch" },
    { model: { provider: "b", model: "mid", thinkingLevel: "off" }, pathId: "mid-branch" },
    { model: { provider: "c", model: "strong", thinkingLevel: "off" }, pathId: "baseline" },
  ],
  label: {
    labelStatus: "usable",
    passingModels: [
      { provider: "b", model: "mid", thinkingLevel: "off" },
      { provider: "c", model: "strong", thinkingLevel: "off" },
    ],
  },
};
const decision: RouterPolicyDecision = {
  ...sourceDecision,
  label: {
    labelStatus: "usable",
    passingModels: [{ provider: "c", model: "strong", thinkingLevel: "off" }],
  },
};
const observations = new Map([
  ["a/cheap:off", [false, false, false]],
  ["b/mid:off", [true, false, true]],
  ["c/strong:off", [true]],
]);
describe("candidateOutcomes", () => {
  it("summarizes official observations without inventing missing attempts", () => {
    expect(candidateOutcomes({ sourceDecision, selectedWorstFirst: models, observationsByModelKey: observations })).toEqual([
      { modelId: "a/cheap:off", costRung: 1, attempts: 3, passes: 0, passRate: 0 },
      { modelId: "b/mid:off", costRung: 2, attempts: 3, passes: 2, passRate: 2 / 3 },
      { modelId: "c/strong:off", costRung: 3, attempts: 1, passes: 1, passRate: 1 },
    ]);
  });

  it("rejects duplicate model configs", () => {
    expect(() => candidateOutcomes({
      sourceDecision,
      selectedWorstFirst: ["a/cheap:off", "a/cheap:off"],
      observationsByModelKey: observations,
    })).toThrow("are the same model config");
  });
});

describe("samplePolicyOfferedVariants", () => {
  it("keeps the full action set and emits deterministic unique subsets", () => {
    const run = () => samplePolicyOfferedVariants({ selectedWorstFirst: models, subsetsPerDecision: 3, rng: createRng(9) });
    expect(run()).toEqual(run());
    expect(run()[0]).toEqual({ offeredModels: models, variant: "full" });
    expect(new Set(run().map((row) => row.offeredModels.join("|"))).size).toBe(run().length);
  });

  it("keeps a required forced fallback in every subset", () => {
    const rows = samplePolicyOfferedVariants({
      selectedWorstFirst: models,
      subsetsPerDecision: 3,
      requiredModel: "c/strong:off",
      rng: createRng(9),
    });
    expect(rows).toHaveLength(3);
    expect(rows.every((row) => row.offeredModels.includes("c/strong:off"))).toBe(true);
  });
});

describe("buildPolicyRowsForDecision", () => {
  it("keeps the complete visible trace and attaches candidate outcomes", () => {
    const messages = [
      { role: "user", content: [{ type: "text", text: "FIRST" }], timestamp: 0 },
      {
        role: "toolResult",
        toolCallId: "t",
        toolName: "bash",
        content: [{ type: "text", text: "LAST" }],
        isError: false,
        timestamp: 0,
      },
    ] as Message[];
    const rows = buildPolicyRowsForDecision({
      decision,
      sourceDecision,
      context: { systemPrompt: "agent prompt", availableTools: [{ name: "bash" }] },
      transcriptMessages: messages,
      selectedWorstFirst: models,
      observationsByModelKey: observations,
      evalMetrics: [{
        key: "bench",
        description: "benchmark",
        n: 100,
        scores: Object.fromEntries(models.map((model) => [model, 0.5])),
      }],
      metricsPerRow: { min: 1, max: 1 },
      subsetsPerDecision: 0,
      rng: createRng(1),
    });
    expect(rows).toHaveLength(1);
    expect(rows[0]?.messages[1].content).toContain("FIRST");
    expect(rows[0]?.messages[1].content).toContain("LAST");
    expect(rows[0]?.messages[1].content).not.toContain("dropped");
    expect(rows[0]?.outcomes).toHaveLength(3);
    expect(rows[0]?.meta).toMatchObject({
      referenceLabel: "c/strong:off",
      hard: true,
      forced: false,
    });
  });

  it("does not mark a row hard when the cheapest action has an observed pass", () => {
    const rows = buildPolicyRowsForDecision({
      decision,
      sourceDecision,
      context: { systemPrompt: "agent prompt", availableTools: [] },
      transcriptMessages: [],
      selectedWorstFirst: models,
      observationsByModelKey: new Map([
        ["a/cheap:off", [false, true]],
        ["b/mid:off", [true, true]],
        ["c/strong:off", [true]],
      ]),
      evalMetrics: [{
        key: "bench",
        description: "benchmark",
        n: 100,
        scores: Object.fromEntries(models.map((model) => [model, 0.5])),
      }],
      metricsPerRow: { min: 1, max: 1 },
      subsetsPerDecision: 0,
      rng: createRng(1),
    });
    expect(rows[0]?.meta).toMatchObject({ hard: false, forced: false });
  });

  it("keeps decision-level hard flags on subset rows", () => {
    const rows = buildPolicyRowsForDecision({
      decision,
      sourceDecision,
      context: { systemPrompt: "agent prompt", availableTools: [] },
      transcriptMessages: [],
      selectedWorstFirst: models,
      observationsByModelKey: new Map([
        ["a/cheap:off", [true]],
        ["b/mid:off", [false]],
        ["c/strong:off", [true]],
      ]),
      evalMetrics: [{
        key: "bench",
        description: "benchmark",
        n: 100,
        scores: Object.fromEntries(models.map((model) => [model, 0.5])),
      }],
      metricsPerRow: { min: 1, max: 1 },
      subsetsPerDecision: 3,
      rng: createRng(9),
    });
    expect(rows.some((row) => !row.meta.offeredModels.includes("a/cheap:off"))).toBe(true);
    expect(rows.every((row) => !row.meta.hard && !row.meta.forced)).toBe(true);
  });

  it("does not infer hardness when the cheapest action has no official outcome", () => {
    const rows = buildPolicyRowsForDecision({
      decision,
      sourceDecision,
      context: { systemPrompt: "agent prompt", availableTools: [] },
      transcriptMessages: [],
      selectedWorstFirst: models,
      observationsByModelKey: new Map([
        ["b/mid:off", [false]],
        ["c/strong:off", [true]],
      ]),
      evalMetrics: [{
        key: "bench",
        description: "benchmark",
        n: 100,
        scores: Object.fromEntries(models.map((model) => [model, 0.5])),
      }],
      metricsPerRow: { min: 1, max: 1 },
      subsetsPerDecision: 0,
      rng: createRng(1),
    });
    expect(rows[0]?.outcomes[0]?.costRung).toBe(2);
    expect(rows[0]?.meta.hard).toBe(false);
  });

  it("forces all-failed variants to offer and reference the configured fallback", () => {
    const rows = buildPolicyRowsForDecision({
      decision: { ...decision, label: { labelStatus: "all_failed" } },
      sourceDecision,
      context: { systemPrompt: "agent prompt", availableTools: [] },
      transcriptMessages: [],
      selectedWorstFirst: models,
      observationsByModelKey: new Map(models.map((model) => [model, [false]])),
      forcedFallbackModel: "c/strong:off",
      evalMetrics: [{
        key: "bench",
        description: "benchmark",
        n: 100,
        scores: Object.fromEntries(models.map((model) => [model, 0.5])),
      }],
      metricsPerRow: { min: 1, max: 1 },
      subsetsPerDecision: 3,
      rng: createRng(9),
    });
    expect(rows).toHaveLength(3);
    expect(rows.every((row) => row.meta.forced)).toBe(true);
    expect(rows.every((row) => row.meta.referenceLabel === "c/strong:off")).toBe(true);
    expect(rows.every((row) => row.meta.offeredModels.includes("c/strong:off"))).toBe(true);
  });

  it("drops decisions whose verification is incomplete", () => {
    const rows = buildPolicyRowsForDecision({
      decision: { ...decision, label: { ...decision.label, labelStatus: "incomplete" } },
      sourceDecision,
      context: { systemPrompt: "agent prompt", availableTools: [] },
      transcriptMessages: [],
      selectedWorstFirst: models,
      observationsByModelKey: observations,
      evalMetrics: [{
        key: "bench",
        description: "benchmark",
        n: 100,
        scores: Object.fromEntries(models.map((model) => [model, 0.5])),
      }],
      metricsPerRow: { min: 1, max: 1 },
      subsetsPerDecision: 0,
      rng: createRng(1),
    });
    expect(rows).toEqual([]);
  });
});

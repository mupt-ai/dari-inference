import { describe, expect, it } from "vitest";
import type { Message } from "@earendil-works/pi-ai";
import type { JsonObject } from "../types.js";
import { createRng } from "../utils/random.js";
import { validateEvals, type EvalMetric } from "./router_evals.js";
import {
  buildRowsForDecision,
  modelConfigId,
  parseModelConfigId,
  renderTranscript,
  sampleOfferedVariants,
  splitTaskIds,
  truncateSegments,
  weakestPassingLabel,
  type RouterDatasetContext,
  type RouterDatasetDecision,
} from "./router_sft_dataset.js";

const RENDER = { maxTranscriptChars: 10000 };
// Fixture helpers filling pi Message fields the renderer never reads.
const userMsg = (text: string): Message => ({ role: "user", content: [{ type: "text", text }], timestamp: 0 });
const assistantMsg = (content: Extract<Message, { role: "assistant" }>["content"]): Message => ({
  role: "assistant",
  content,
  api: "anthropic-messages",
  provider: "anthropic",
  model: "m",
  usage: {} as Extract<Message, { role: "assistant" }>["usage"],
  stopReason: "stop",
  timestamp: 0,
});
const toolResultMsg = (text: string, isError: boolean): Message => ({
  role: "toolResult",
  toolCallId: "t1",
  toolName: "bash",
  content: [{ type: "text", text }],
  isError,
  timestamp: 0,
});
// Huge n makes the binomial standard error vanish, so jittered scores round
// back to the raw values and prompt assertions stay deterministic.
const exactMetric = (key: string, scores: Record<string, number>): EvalMetric => ({
  key,
  description: `${key} benchmark`,
  n: 1e12,
  scores,
});
const BUILD_LIMITS = { maxPromptChars: 12000, metricsPerRow: { min: 1, max: 1 } };

describe("modelConfigId", () => {
  it("round-trips through parse", () => {
    const ref = { provider: "fireworks", model: "glm-5p2", thinkingLevel: "xhigh" } as const;
    expect(parseModelConfigId(modelConfigId(ref))).toEqual(ref);
  });

  it("rejects malformed ids", () => {
    expect(() => parseModelConfigId("no-slash:xhigh")).toThrow(/Invalid model config id/);
    expect(() => parseModelConfigId("openai/gpt-5.5")).toThrow(/Invalid model config id/);
  });
});

describe("weakestPassingLabel", () => {
  it("picks the first passing model in worst-first order", () => {
    const offered = ["a/cheap:off", "b/mid:medium", "c/big:xhigh"];
    expect(weakestPassingLabel(offered, new Set(["b/mid:medium", "c/big:xhigh"]))).toBe("b/mid:medium");
    expect(weakestPassingLabel(offered, new Set(["c/big:xhigh"]))).toBe("c/big:xhigh");
    expect(weakestPassingLabel(offered, new Set())).toBeUndefined();
  });
});

describe("sampleOfferedVariants", () => {
  const selected = ["a/m1:off", "b/m2:off", "c/m3:off", "d/m4:off"];

  it("always emits the full set first, then valid subsets", () => {
    const variants = sampleOfferedVariants({
      selectedWorstFirst: selected,
      passing: new Set(["c/m3:off"]),
      subsetsPerFork: 3,
      rng: createRng(42),
    });
    expect(variants[0]).toEqual({ offeredModels: selected, variant: "full" });
    for (const variant of variants.slice(1)) {
      expect(variant.offeredModels.length).toBeGreaterThanOrEqual(2);
      expect(variant.offeredModels).toContain("c/m3:off");
    }
  });

  it("is deterministic for a given seed", () => {
    const run = () =>
      sampleOfferedVariants({
        selectedWorstFirst: selected,
        passing: new Set(["b/m2:off", "d/m4:off"]),
        subsetsPerFork: 3,
        rng: createRng(7),
      });
    expect(run()).toEqual(run());
  });

  it("returns nothing when no selected model passes", () => {
    const variants = sampleOfferedVariants({
      selectedWorstFirst: selected,
      passing: new Set(["z/other:off"]),
      subsetsPerFork: 3,
      rng: createRng(1),
    });
    expect(variants).toEqual([]);
  });
});

describe("renderTranscript", () => {
  const messages: Message[] = [
    userMsg("fix the bug"),
    assistantMsg([
      { type: "thinking", thinking: "secret reasoning" },
      { type: "toolCall", id: "t1", name: "bash", arguments: { command: "ls" } },
    ]),
    toolResultMsg("x".repeat(500), false),
  ];

  it("strips thinking blocks and keeps tool results whole", () => {
    const text = renderTranscript(messages, RENDER);
    expect(text).not.toContain("secret reasoning");
    expect(text).toContain("[assistant tool call] bash");
    expect(text).toContain("[tool result: bash]");
    expect(text).toContain("x".repeat(500));
  });

  it("renders tool call payloads", () => {
    const text = renderTranscript(
      [assistantMsg([{ type: "toolCall", id: "t1", name: "bash", arguments: { command: "ls" } }])],
      RENDER,
    );
    expect(text).toContain('bash({"command":"ls"})');
  });

  it("marks tool errors", () => {
    const text = renderTranscript([toolResultMsg("boom", true)], RENDER);
    expect(text).toContain("[tool error: bash]");
  });
});

describe("truncateSegments", () => {
  it("keeps the tail and drops from the beginning", () => {
    const segments = ["FIRST", ...Array.from({ length: 50 }, (_, index) => `mid-${index}-${"y".repeat(50)}`), "LAST"];
    const text = truncateSegments(segments, 500);
    expect(text.startsWith("[...")).toBe(true);
    expect(text).toContain("earlier messages dropped");
    expect(text).not.toContain("FIRST");
    expect(text.endsWith("LAST")).toBe(true);
    expect(text.length).toBeLessThanOrEqual(500);
  });

  it("keeps the newest tail of a single over-budget segment", () => {
    const text = truncateSegments(["a".repeat(100) + "TAIL"], 80);
    expect(text.endsWith("TAIL")).toBe(true);
    expect(text.length).toBeLessThanOrEqual(80);
  });

  it("never exceeds the char budget when truncating", () => {
    for (const budget of [200, 350, 500, 900]) {
      const segments = ["F".repeat(80), ...Array.from({ length: 40 }, (_, index) => `seg-${index}-${"z".repeat(37)}`)];
      expect(truncateSegments(segments, budget).length).toBeLessThanOrEqual(budget);
    }
  });

  it("returns everything when under budget", () => {
    expect(truncateSegments(["a", "b"], 100)).toBe("a\n\nb");
  });
});

describe("splitTaskIds", () => {
  it("is deterministic and sized by fraction", () => {
    const taskIds = Array.from({ length: 20 }, (_, index) => `task-${index}`);
    const first = splitTaskIds(taskIds, 0.1, createRng(3));
    const second = splitTaskIds(taskIds, 0.1, createRng(3));
    expect([...first].sort()).toEqual([...second].sort());
    expect(first.size).toBe(2);
  });

  it("returns an empty val set when valFraction is 0", () => {
    expect(splitTaskIds(["a", "b", "c"], 0, createRng(3)).size).toBe(0);
  });
});

describe("validateEvals", () => {
  const wrap = (scores: JsonObject): JsonObject => ({
    metrics: [{ key: "bench", description: "bench benchmark", n: 100, scores }],
  });

  it("requires a score for every selected model and drops unselected configs", () => {
    expect(() => validateEvals(wrap({ "a/m:off": 0.5 }), ["a/m:off", "b/m:off"])).toThrow(/missing eval scores/);
    expect(validateEvals(wrap({ "a/m:off": 0.5, "z/other:off": 0.1 }), ["a/m:off"])).toEqual([
      { key: "bench", description: "bench benchmark", n: 100, scores: { "a/m:off": 0.5 } },
    ]);
    expect(validateEvals(wrap({ "a/m:off": 0.5 }), ["a/m:off"])).toEqual([
      { key: "bench", description: "bench benchmark", n: 100, scores: { "a/m:off": 0.5 } },
    ]);
  });

  it("rejects scores outside 0-1 and non-finite values", () => {
    expect(() => validateEvals(wrap({ "a/m:off": "high" }), ["a/m:off"])).toThrow(/0-1 number/);
    expect(() => validateEvals(wrap({ "a/m:off": 62.1 }), ["a/m:off"])).toThrow(/0-1 number/);
    expect(() => validateEvals(wrap({ "a/m:off": Number.NaN }), ["a/m:off"])).toThrow(/0-1 number/);
  });

  it("requires a metrics array with description; task count is optional", () => {
    expect(() => validateEvals({ "a/m:off": 0.5 }, ["a/m:off"])).toThrow(/"metrics" array/);
    expect(() => validateEvals({ metrics: [] }, ["a/m:off"])).toThrow(/"metrics" array/);
    expect(() => validateEvals({ metrics: [{ key: "bench", n: 100, scores: { "a/m:off": 0.5 } }] }, ["a/m:off"])).toThrow(/description/);
    expect(() => validateEvals({ metrics: [{ key: "bench", description: "d", n: -1, scores: { "a/m:off": 0.5 } }] }, ["a/m:off"])).toThrow(
      /task count/,
    );
    expect(validateEvals({ metrics: [{ key: "bench", description: "d", scores: { "a/m:off": 0.5 } }] }, ["a/m:off"])).toEqual([
      { key: "bench", description: "d", scores: { "a/m:off": 0.5 } },
    ]);
  });
});

describe("buildRowsForDecision", () => {
  const context: RouterDatasetContext = {
    systemPrompt: "You are a careful coding agent.",
    availableTools: [{ name: "bash" }, { name: "read" }],
  };
  const decision: RouterDatasetDecision = {
    decisionId: "task-1--turn-006",
    taskId: "task-1",
    turn: 6,
    contextPath: "contexts/baseline/turn-006.json.gz",
    candidates: [
      { model: { provider: "a", model: "cheap", thinkingLevel: "off" }, pathId: "branch-turn-006--a--cheap--off" },
      { model: { provider: "b", model: "mid", thinkingLevel: "off" }, pathId: "branch-turn-006--b--mid--off" },
      { model: { provider: "c", model: "big", thinkingLevel: "off" }, pathId: "baseline" },
    ],
    label: {
      labelStatus: "usable",
      passingModels: [
        { provider: "b", model: "mid", thinkingLevel: "off" },
        { provider: "c", model: "big", thinkingLevel: "off" },
      ],
    },
  };
  const transcriptMessages: Message[] = [userMsg("fix it"), assistantMsg([{ type: "text", text: "on it" }])];
  const rawScores = { "a/cheap:off": 0.2, "b/mid:off": 0.4, "c/big:off": 0.8 };
  const evalMetrics = [exactMetric("bench", rawScores)];
  const selected = ["a/cheap:off", "b/mid:off", "c/big:off"];

  it("labels each variant with the weakest passing offered model", () => {
    const rows = buildRowsForDecision({
      decision,
      context,
      transcriptMessages,
      selectedWorstFirst: selected,
      evalMetrics,
      subsetsPerFork: 3,
      rng: createRng(11),
      ...BUILD_LIMITS,
    });
    expect(rows.length).toBeGreaterThanOrEqual(1);
    expect(rows[0]?.meta.variant).toBe("full");
    expect(rows[0]?.meta.label).toBe("b/mid:off");
    expect(rows[0]?.meta.evalMetrics).toEqual(["bench"]);
    expect(rows[0]?.messages[2].content).toBe(JSON.stringify({ provider: "b", model: "mid", thinkingLevel: "off" }));
    for (const row of rows) {
      const offeredPassing = row.meta.offeredModels.filter((id) => ["b/mid:off", "c/big:off"].includes(id));
      expect(row.meta.label).toBe(offeredPassing[0]);
      expect(row.messages[1].content).toContain("fix it");
      expect(row.messages[1].content).toContain("Benchmarks (0-1 pass fraction");
      expect(row.messages[1].content).toContain("- bench: bench benchmark");
      expect(row.messages[1].content).toContain(`- ${row.meta.label} (bench: ${rawScores[row.meta.label as keyof typeof rawScores]})`);
    }
  });

  it("jitters scores within the metric's error bars", () => {
    const noisyMetrics = [{ key: "noisy", description: "noisy benchmark", n: 100, scores: rawScores }];
    const rows = buildRowsForDecision({
      decision,
      context,
      transcriptMessages,
      selectedWorstFirst: selected,
      evalMetrics: noisyMetrics,
      subsetsPerFork: 3,
      rng: createRng(11),
      ...BUILD_LIMITS,
    });
    const scores = rows.flatMap((row) => {
      const match = row.messages[1].content.match(/- b\/mid:off \(noisy: ([\d.]+)\)/);
      return match ? [Number(match[1])] : [];
    });
    expect(scores.length).toBeGreaterThanOrEqual(2);
    // stderr = sqrt(0.4*0.6/100) ~ 0.049; draws are clamped at 2.5 stderr.
    for (const score of scores) {
      expect(score).toBeGreaterThanOrEqual(0.4 - 2.5 * 0.049 - 1e-9);
      expect(score).toBeLessThanOrEqual(0.4 + 2.5 * 0.049 + 1e-9);
    }
    expect(new Set(scores).size).toBeGreaterThan(1);
  });

  it("matches candidates across provider alias spellings", () => {
    const aliasDecision: RouterDatasetDecision = {
      ...decision,
      candidates: [
        {
          model: { provider: "fireworks", model: "accounts/fireworks/models/glm-5p2", thinkingLevel: "xhigh" },
          pathId: "branch-turn-006--fireworks--glm-5p2--xhigh",
        },
        { model: { provider: "openai", model: "gpt-5.5", thinkingLevel: "xhigh" }, pathId: "baseline" },
      ],
      label: {
        labelStatus: "usable",
        passingModels: [
          { provider: "fireworks", model: "accounts/fireworks/models/glm-5p2", thinkingLevel: "xhigh" },
          { provider: "openai", model: "gpt-5.5", thinkingLevel: "xhigh" },
        ],
      },
    };
    const rows = buildRowsForDecision({
      decision: aliasDecision,
      context,
      transcriptMessages,
      selectedWorstFirst: ["fireworks/glm-5p2:xhigh", "openai/gpt-5.5:xhigh"],
      evalMetrics: [exactMetric("bench", { "fireworks/glm-5p2:xhigh": 0.5, "openai/gpt-5.5:xhigh": 0.7 })],
      subsetsPerFork: 0,
      rng: createRng(11),
      ...BUILD_LIMITS,
    });
    expect(rows[0]?.meta.offeredModels).toEqual(["fireworks/glm-5p2:xhigh", "openai/gpt-5.5:xhigh"]);
    expect(rows[0]?.meta.label).toBe("fireworks/glm-5p2:xhigh");
  });

  it("fails fast when the prompt prefix leaves no transcript budget", () => {
    expect(() =>
      buildRowsForDecision({
        decision,
        context,
        transcriptMessages,
        selectedWorstFirst: selected,
        evalMetrics,
        subsetsPerFork: 0,
        rng: createRng(11),
        maxPromptChars: 300,
        metricsPerRow: { min: 1, max: 1 },
      }),
    ).toThrow(/raise the cap/);
  });

  it("keeps the whole user prompt within maxPromptChars", () => {
    const longMessages: Message[] = [userMsg("fix it ".repeat(400)), assistantMsg([{ type: "text", text: "step ".repeat(400) }])];
    const rows = buildRowsForDecision({
      decision,
      context,
      transcriptMessages: longMessages,
      selectedWorstFirst: selected,
      evalMetrics,
      subsetsPerFork: 0,
      rng: createRng(11),
      maxPromptChars: 3000,
      metricsPerRow: { min: 1, max: 1 },
    });
    expect(rows[0]?.messages[1].content.length).toBeLessThanOrEqual(3000);
  });

  it("drops forks whose labelStatus is not usable", () => {
    const rows = buildRowsForDecision({
      decision: { ...decision, label: { labelStatus: "incomplete" } },
      context,
      transcriptMessages,
      selectedWorstFirst: selected,
      evalMetrics,
      subsetsPerFork: 3,
      rng: createRng(11),
      ...BUILD_LIMITS,
    });
    expect(rows).toEqual([]);
  });

  it("drops forks with no passing model among the selected set", () => {
    const rows = buildRowsForDecision({
      decision,
      context,
      transcriptMessages,
      selectedWorstFirst: ["a/cheap:off"],
      evalMetrics: [exactMetric("bench", { "a/cheap:off": 0.2 })],
      subsetsPerFork: 3,
      rng: createRng(11),
      ...BUILD_LIMITS,
    });
    expect(rows).toEqual([]);
  });

  it("rejects --models entries that canonicalize to the same config", () => {
    expect(() =>
      buildRowsForDecision({
        decision,
        context,
        transcriptMessages,
        selectedWorstFirst: ["fireworks/glm-5p2:xhigh", "fireworks/accounts/fireworks/models/glm-5p2:xhigh"],
        evalMetrics: [
          exactMetric("bench", { "fireworks/glm-5p2:xhigh": 0.5, "fireworks/accounts/fireworks/models/glm-5p2:xhigh": 0.6 }),
        ],
        subsetsPerFork: 0,
        rng: createRng(11),
        ...BUILD_LIMITS,
      }),
    ).toThrow(/same model config/);
  });

  it("only offers models that exist as candidates", () => {
    const rows = buildRowsForDecision({
      decision,
      context,
      transcriptMessages,
      selectedWorstFirst: [...selected, "d/absent:off"],
      evalMetrics: [exactMetric("bench", { ...rawScores, "d/absent:off": 0.9 })],
      subsetsPerFork: 0,
      rng: createRng(11),
      ...BUILD_LIMITS,
    });
    expect(rows[0]?.meta.offeredModels).toEqual(selected);
  });
});

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { parseCli } from "../args.js";
import { resolveOptions } from "./run-options.js";

const roots: string[] = [];

afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

function options(...argv: string[]) {
  return resolveOptions(parseCli([
    "run-swebench-grpo",
    "--router-id",
    "router-1",
    "--organization-id",
    "org-1",
    "--policy-endpoint",
    "https://policy.example.test",
    ...argv,
  ]).flags);
}

describe("SWE-bench GRPO options", () => {
  it("uses grouped trajectories and training mode by default", () => {
    expect(options()).toMatchObject({
      mode: "train",
      continueGrpoCheckpoint: false,
      trajectoryCount: 6,
      trajectoryConcurrency: 6,
      groupSeeds: [42, 43, 44, 45, 46, 47, 48, 49, 50, 51],
      agentStepPenaltyWeight: 0,
      thinkingTokenPenaltyWeight: 0,
    });
  });

  it("uses one fixed-policy trajectory per task in evaluation mode", () => {
    expect(options("--evaluation", "--tasks", "5")).toMatchObject({
      mode: "evaluation",
      taskCount: 5,
      trajectoryCount: 1,
      trajectoryConcurrency: 1,
    });
    expect(() => options("--tasks", "5")).toThrow(
      "--tasks must be between 8 and 40 in train mode",
    );
  });

  it("accepts up to forty sequential training task groups", () => {
    expect(options("--tasks", "40")).toMatchObject({
      mode: "train",
      taskCount: 40,
    });
    expect(() => options("--tasks", "41")).toThrow(
      "--tasks must be between 8 and 40 in train mode",
    );
    expect(() => options("--evaluation", "--tasks", "13")).toThrow(
      "--tasks must be between 1 and 12 in evaluation mode",
    );
  });

  it("accepts exact per-task group seeds", () => {
    expect(
      options(
        "--tasks",
        "8",
        "--group-seeds",
        "42,43,20260724,20260725,20260734,20260735,20260744,20260745",
      ),
    ).toMatchObject({
      seed: 42,
      groupSeeds: [
        42,
        43,
        20260724,
        20260725,
        20260734,
        20260735,
        20260744,
        20260745,
      ],
    });
    expect(() => options("--tasks", "8", "--group-seeds", "42,43")).toThrow(
      "--group-seeds must contain exactly 8 comma-separated seeds",
    );
  });

  it("accepts an explicit preferred-model bonus for a later training phase", () => {
    expect(
      options(
        "--preference-bonus-weight",
        "0.15",
        "--preferred-models",
        "zai-org/GLM-5.2,fireworks/deepseek-ai/DeepSeek-V4-Flash",
      ),
    ).toMatchObject({
      preferenceBonusWeight: 0.15,
      preferredModels: [
        "zai-org/GLM-5.2",
        "fireworks/deepseek-ai/DeepSeek-V4-Flash",
      ],
    });
    expect(() => options("--preference-bonus-weight", "0.15")).toThrow(
      "requires --preferred-models",
    );
  });

  it("accepts an explicit agent-step penalty for executor model-call pressure", () => {
    expect(options("--agent-step-penalty-weight", "0.005")).toMatchObject({
      agentStepPenaltyWeight: 0.005,
      thinkingTokenPenaltyWeight: 0,
    });
    expect(() => options("--agent-step-penalty-weight", "-0.1")).toThrow(
      "--agent-step-penalty-weight must be finite and non-negative",
    );
  });

  it("prompts with raw eval scores unless candidate standing is requested", () => {
    expect(options()).toMatchObject({ evalScoreFormat: "raw" });
    expect(options("--eval-score-format", "standing")).toMatchObject({ evalScoreFormat: "standing" });
    expect(() => options("--eval-score-format", "z")).toThrow(
      "--eval-score-format must be one of standing, raw",
    );
  });

  it("accepts an explicit thinking-token penalty for router verbosity", () => {
    expect(options("--thinking-token-penalty-weight", "0.02")).toMatchObject({
      thinkingTokenPenaltyWeight: 0.02,
    });
    expect(() => options("--thinking-token-penalty-weight", "-0.1")).toThrow(
      "--thinking-token-penalty-weight must be finite and non-negative",
    );
    expect(() =>
      options(
        "--agent-step-penalty-weight",
        "0.5",
        "--thinking-token-penalty-weight",
        "0.5",
      ),
    ).toThrow("must sum to less than 0.95");
    expect(() =>
      options(
        "--agent-step-penalty-weight",
        "0.9",
        "--preference-bonus-weight",
        "0.05",
        "--preferred-models",
        "openai/gpt-5.6-sol",
      ),
    ).toThrow("sum to less than 0.95");
  });

  it("accepts a runtime stop gate before the next task group starts", () => {
    expect(options("--tasks", "40", "--stop-after-tasks", "20")).toMatchObject({
      taskCount: 40,
      stopAfterTaskCount: 20,
    });
    expect(() => options("--tasks", "8", "--stop-after-tasks", "9")).toThrow(
      "--stop-after-tasks cannot exceed the total selected task count",
    );
    expect(
      options("--tasks", "8", "--harbor-tasks", "1", "--stop-after-tasks", "9"),
    ).toMatchObject({ stopAfterTaskCount: 9, totalTaskCount: 9 });
  });

  it("adds harbor tasks on top of the SWE-bench selection", () => {
    expect(options("--tasks", "30", "--harbor-tasks", "20")).toMatchObject({
      taskCount: 30,
      harborTaskCount: 20,
      harborDataset: "dari-ai/nextjs-selfbench",
      totalTaskCount: 50,
      groupSeeds: Array.from({ length: 50 }, (_, index) => 42 + index),
    });
    expect(() => options("--tasks", "40", "--harbor-tasks", "21")).toThrow(
      "--tasks plus --harbor-tasks must be at most 60",
    );
    expect(() => options("--harbor-tasks", "48")).toThrow(
      "--harbor-tasks must be at most 47",
    );
  });

  it("loads exact mixed-source groups and seeds from a pinned group plan", () => {
    const root = mkdtempSync(join(tmpdir(), "grpo-group-plan-options-"));
    roots.push(root);
    const setA = join(root, "setA.json");
    const setB = join(root, "setB.json");
    const evalCatalog = join(root, "eval-catalog.json");
    const groupPlan = join(root, "groups.json");
    writeFileSync(setA, "{}\n");
    writeFileSync(setB, "{}\n");
    writeFileSync(evalCatalog, "[]\n");
    writeFileSync(
      groupPlan,
      `${JSON.stringify({
        schemaVersion: 1,
        kind: "grpo_group_plan",
        groups: Array.from({ length: 8 }, (_, index) => ({
          seed: 100 + index,
          row: index < 5
            ? { instance_id: `swe-${index}`, _candidate_set: index % 2 === 0 ? "setA" : "setB" }
            : {
                instance_id: `harbor-${index}`,
                _task_source: "harbor",
                _harbor_dataset: "dari-ai/nextjs-selfbench",
                _harbor_revision: "revision-1",
                _candidate_set: index % 2 === 0 ? "setA" : "setB",
              },
        })),
      }, null, 2)}\n`,
    );

    expect(
      options(
        "--group-plan",
        groupPlan,
        "--candidate-sets",
        `${setA},${setB}`,
        "--eval-catalog",
        evalCatalog,
      ),
    ).toMatchObject({
      taskCount: 5,
      harborTaskCount: 3,
      totalTaskCount: 8,
      setsPerTask: 1,
      groupSeeds: [100, 101, 102, 103, 104, 105, 106, 107],
      groupPlan: { path: groupPlan, sha256: expect.stringMatching(/^[a-f0-9]{64}$/) },
    });
    expect(() =>
      options(
        "--group-plan",
        groupPlan,
        "--candidate-sets",
        `${setA},${setB}`,
        "--eval-catalog",
        evalCatalog,
        "--tasks",
        "8",
      ),
    ).toThrow("--group-plan cannot be combined with selection flags: --tasks");
    expect(() =>
      options("--group-plan", groupPlan, "--candidate-sets", `${setA},${setB}`)
    ).toThrow("Multi-set runs require --eval-catalog");
  });

  it("marks a later training phase as a GRPO-checkpoint continuation", () => {
    expect(options("--continue-grpo-checkpoint")).toMatchObject({
      mode: "train",
      continueGrpoCheckpoint: true,
    });
  });
});

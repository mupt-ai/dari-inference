import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import type { ModelRef } from "../types.js";
import type { RouterDatasetDecision } from "../dataset/router_sft_dataset.js";
import { mergeVerifiedDecisions, selectHardDecisions } from "./verify-router-decisions.js";

const cheap: ModelRef = { provider: "test", model: "cheap", thinkingLevel: "high" };
const mid: ModelRef = { provider: "test", model: "mid", thinkingLevel: "high" };
const strong: ModelRef = { provider: "test", model: "strong", thinkingLevel: "high" };
const roots: string[] = [];

afterEach(async () => {
  await Promise.all(roots.splice(0).map((root) => rm(root, { recursive: true, force: true })));
});

describe("selectHardDecisions", () => {
  it("selects only usable decisions whose first candidate failed", async () => {
    const runDir = await makeRun([
      decision("hard", "task-b", 2, "usable", [mid, strong]),
      decision("easy", "task-a", 1, "usable", [cheap, mid, strong]),
      decision("failed", "task-a", 2, "all_failed", []),
      decision("incomplete", "task-a", 3, "incomplete", []),
    ], ["task-a", "task-b"]);

    const selection = await selectHardDecisions(runDir);

    expect(selection.rows).toEqual([{
      taskId: "task-b",
      turn: 2,
      decisionId: "hard",
      label: "test/mid:high",
      firstCandidate: "test/cheap:high",
      candidateCount: 3,
      passingModels: ["test/mid:high", "test/strong:high"],
    }]);
    expect(selection.summary).toMatchObject({
      totalDecisions: 4,
      usableDecisions: 2,
      allFailedDecisions: 1,
      incompleteDecisions: 1,
      hardDecisions: 1,
      taskCount: 1,
      plannedForksPerSample: 2,
    });
  });
});

describe("mergeVerifiedDecisions", () => {
  it("uses the weakest candidate that passed in every verification sample", async () => {
    const sourceDecision = decision("hard", "task-a", 1, "usable", [mid, strong]);
    const sourceRunDir = await makeRun([sourceDecision], ["task-a"]);
    const outRunDir = `${sourceRunDir}-verified`;
    await cp(sourceRunDir, outRunDir, { recursive: true });
    roots.push(outRunDir);
    const firstRunDir = await makeRun([decision("hard", "task-a", 1, "usable", [mid, strong])], ["task-a"]);
    const secondRunDir = await makeRun([decision("hard", "task-a", 1, "usable", [strong])], ["task-a"]);
    const forksFile = join(sourceRunDir, "hard-forks.jsonl");
    await writeFile(forksFile, `${JSON.stringify({ decisionId: "hard" })}\n`, "utf8");

    const summary = await mergeVerifiedDecisions({
      sourceRunDir,
      outRunDir,
      forksFile,
      verificationRunDirs: [firstRunDir, secondRunDir],
    });

    expect(summary).toMatchObject({
      selectedDecisions: 1,
      rewrittenFiles: 1,
      rewrittenRows: 1,
      changedLabels: 1,
      sourceLabelHistogram: { "test/mid:high": 1 },
      verifiedLabelHistogram: { "test/strong:high": 1 },
    });
    const merged = await readDecisions(outRunDir);
    expect(merged[0]?.label).toMatchObject({
      labelStatus: "usable",
      passingModels: [strong],
      failingModels: [cheap, mid],
      preferredModel: strong,
      preferenceRule: "verified_all_pass_2x_first_passing_model_order",
    });
    expect((merged[0] as RouterDatasetDecision & { verification: unknown }).verification).toMatchObject({
      method: "all_verification_runs_must_pass",
      sourceLabel: "test/mid:high",
      perRunLabelStatus: ["usable", "usable"],
      perRunPassingModels: [["test/mid:high", "test/strong:high"], ["test/strong:high"]],
    });
    expect((await readDecisions(sourceRunDir))[0]?.label.preferredModel).toEqual(mid);
  });

  it("refuses to merge an incomplete verification sample", async () => {
    const sourceRunDir = await makeRun([decision("hard", "task-a", 1, "usable", [mid])], ["task-a"]);
    const outRunDir = `${sourceRunDir}-verified`;
    await cp(sourceRunDir, outRunDir, { recursive: true });
    roots.push(outRunDir);
    const incompleteRunDir = await makeRun(
      [decision("hard", "task-a", 1, "incomplete", [mid])],
      ["task-a"],
    );
    const forksFile = join(sourceRunDir, "hard-forks.jsonl");
    await writeFile(forksFile, `${JSON.stringify({ decisionId: "hard" })}\n`, "utf8");

    await expect(mergeVerifiedDecisions({
      sourceRunDir,
      outRunDir,
      forksFile,
      verificationRunDirs: [incompleteRunDir],
    })).rejects.toThrow("verification runs must be complete before merging");
  });
});

function decision(
  decisionId: string,
  taskId: string,
  turn: number,
  labelStatus: string,
  passingModels: ModelRef[],
): RouterDatasetDecision {
  const candidates = [cheap, mid, strong];
  return {
    decisionId,
    taskId,
    turn,
    contextPath: `contexts/${decisionId}.json.gz`,
    candidates: candidates.map((model, index) => ({ model, pathId: `path-${index}` })),
    label: {
      labelStatus,
      passingModels,
      failingModels: candidates.filter((candidate) => !passingModels.includes(candidate)),
      ...(passingModels[0] ? { preferredModel: passingModels[0] } : {}),
    },
  };
}

async function makeRun(decisions: RouterDatasetDecision[], taskOrder: string[]): Promise<string> {
  const runDir = await mkdtemp(join(tmpdir(), "router-verification-"));
  roots.push(runDir);
  await writeFile(
    join(runDir, "batch.json"),
    `${JSON.stringify({ tasks: taskOrder.map((taskId, index) => ({ taskId, index })) })}\n`,
    "utf8",
  );
  for (const taskId of taskOrder) {
    const taskDecisions = decisions.filter((row) => row.taskId === taskId);
    const resultDir = join(runDir, "tasks", taskId, "result");
    await mkdir(resultDir, { recursive: true });
    await writeFile(
      join(resultDir, "decisions.jsonl"),
      taskDecisions.map((row) => JSON.stringify(row)).join("\n") + (taskDecisions.length > 0 ? "\n" : ""),
      "utf8",
    );
  }
  return runDir;
}

async function readDecisions(runDir: string): Promise<RouterDatasetDecision[]> {
  const text = await readFile(join(runDir, "tasks", "task-a", "result", "decisions.jsonl"), "utf8");
  return text.trim().split("\n").map((line) => JSON.parse(line) as RouterDatasetDecision);
}

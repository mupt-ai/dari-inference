import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gunzipSync, gzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import { parseTrajectoryForReverify } from "./reverify.js";
import { exportReverifiedTraining, type ReverifyRecordForRelabel } from "../../adapters/swebench/reverify_swebench_training.js";
import type { ModelRef } from "../../types.js";

const bestModel: ModelRef = { provider: "openai", model: "gpt-5.5", thinkingLevel: "xhigh" };
const otherModel: ModelRef = { provider: "fireworks", model: "glm-5p2", thinkingLevel: "xhigh" };
const branchPathId = "branch-turn-004--fireworks--glm-5p2--xhigh";

describe("parseTrajectoryForReverify", () => {
  it("skips corrupt/minimal non-testable trajectory rows instead of throwing", () => {
    expect(parseTrajectoryForReverify({ trajectoryId: "missing-final-snapshot" })).toBeUndefined();
    expect(parseTrajectoryForReverify(null)).toBeUndefined();
    expect(parseTrajectoryForReverify({ trajectoryId: "ok", finalSnapshotId: "im-123" })).toMatchObject({
      trajectoryId: "ok",
      finalSnapshotId: "im-123",
    });
  });
});

describe("exportReverifiedTraining", () => {
  it("rewrites path outcomes and refreshes decisions.jsonl labels without touching raw contexts", async () => {
    const dir = await mkdtemp(join(tmpdir(), "swebench-reverify-training-"));
    try {
      const resultDir = join(dir, "result");
      const contextPath = "contexts/baseline/turn-004.json.gz";
      await mkdir(join(resultDir, "contexts", "baseline"), { recursive: true });
      await writeFile(
        join(resultDir, "paths.jsonl"),
        [
          { pathId: "baseline", status: "completed", test: { passed: false, exitCode: 1 } },
          { pathId: branchPathId, branchFromTurn: 4, branchModel: otherModel, status: "completed", test: { passed: false, exitCode: 1 } },
        ].map((row) => JSON.stringify(row)).join("\n") + "\n",
        "utf8",
      );
      await writeFile(join(resultDir, "turns.jsonl"), JSON.stringify({ pathId: "baseline", turn: 4, contextPath }) + "\n", "utf8");
      const rawContext = {
        kind: "sandbox_turn_raw_context",
        pathId: "baseline",
        turn: 4,
        model: bestModel,
      };
      await writeGzipJson(join(resultDir, contextPath), rawContext);
      await writeFile(
        join(resultDir, "decisions.jsonl"),
        JSON.stringify({
          schemaVersion: 1,
          kind: "router_decision",
          decisionId: "task--turn-004",
          taskId: "task",
          pathId: "baseline",
          turn: 4,
          contextPath,
          rolloutPolicy: "suffix_owner",
          candidates: [
            { model: otherModel, pathId: branchPathId },
            { model: bestModel, pathId: "baseline" },
          ],
          label: { labelStatus: "all_failed", passingModels: [], failingModels: [otherModel, bestModel] },
        }) + "\n",
        "utf8",
      );

      await expect(
        exportReverifiedTraining({
          context: {
            resultDir,
            reverifyDir: join(resultDir, "reverify-official"),
            bestModel,
            runJson: { runId: "run" },
            testCommandHash: "sha256:test",
          },
          records: new Map([
            ["baseline", reverify(false, 1)],
            [branchPathId, reverify(true, 0)],
          ]),
        }),
      ).resolves.toMatchObject({ written: true, inputExampleCount: 1, exampleCount: 1 });

      expect(await readJsonl(join(resultDir, "paths.jsonl"))).toMatchObject([
        { pathId: "baseline", status: "completed", test: { passed: false, exitCode: 1 } },
        { pathId: branchPathId, status: "completed", test: { passed: true, exitCode: 0 } },
      ]);
      const [decision] = await readJsonl(join(resultDir, "decisions.jsonl"));
      expect(decision).toMatchObject({
        decisionId: "task--turn-004",
        label: {
          labelStatus: "usable",
          passingModels: [otherModel],
          failingModels: [bestModel],
          preferredModel: otherModel,
          preferenceRule: "first_passing_model_order",
        },
      });
      // Raw contexts stay untouched and label-free.
      expect(await readGzipJson(join(resultDir, contextPath))).toEqual(rawContext);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("skips the refresh when no decisions file exists", async () => {
    const dir = await mkdtemp(join(tmpdir(), "swebench-reverify-nodecisions-"));
    try {
      const resultDir = join(dir, "result");
      await mkdir(resultDir, { recursive: true });
      await writeFile(join(resultDir, "paths.jsonl"), JSON.stringify({ pathId: "baseline", status: "completed", test: { passed: false, exitCode: 1 } }) + "\n", "utf8");

      await expect(
        exportReverifiedTraining({
          context: {
            resultDir,
            reverifyDir: join(resultDir, "reverify-official"),
            bestModel,
            runJson: { runId: "run" },
            testCommandHash: "sha256:test",
          },
          records: new Map([["baseline", reverify(true, 0)]]),
        }),
      ).resolves.toMatchObject({ written: false, reason: "decisions_file_missing" });

      expect(await readJsonl(join(resultDir, "paths.jsonl"))).toMatchObject([
        { pathId: "baseline", status: "completed", test: { passed: true, exitCode: 0 } },
      ]);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("does not drop malformed path rows", async () => {
    const dir = await mkdtemp(join(tmpdir(), "swebench-reverify-bad-paths-"));
    try {
      const resultDir = join(dir, "result");
      const pathsPath = join(resultDir, "paths.jsonl");
      const originalPaths = [
        JSON.stringify({ pathId: "baseline", status: "completed", test: { passed: false, exitCode: 1 } }),
        JSON.stringify({ status: "completed", test: { passed: true, exitCode: 0 } }),
      ].join("\n") + "\n";
      await mkdir(resultDir, { recursive: true });
      await writeFile(pathsPath, originalPaths, "utf8");

      await expect(
        exportReverifiedTraining({
          context: {
            resultDir,
            reverifyDir: join(resultDir, "reverify-official"),
            bestModel,
            runJson: { runId: "run" },
            testCommandHash: "sha256:test",
          },
          records: new Map([["baseline", reverify(true, 0)]]),
        }),
      ).resolves.toMatchObject({ written: false, reason: "raw_context_paths_missing" });

      expect(await readFile(pathsPath, "utf8")).toBe(originalPaths);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("leaves all labels untouched when a decision has invalid candidates", async () => {
    const dir = await mkdtemp(join(tmpdir(), "swebench-reverify-bad-candidates-"));
    try {
      const resultDir = join(dir, "result");
      const pathsPath = join(resultDir, "paths.jsonl");
      const decisionsPath = join(resultDir, "decisions.jsonl");
      const originalPaths = JSON.stringify({ pathId: "baseline", status: "completed", test: { passed: false, exitCode: 1 } }) + "\n";
      const originalDecisions = JSON.stringify({
        decisionId: "bad-candidates",
        candidates: [{ model: bestModel }],
        label: { labelStatus: "all_failed", passingModels: [], failingModels: [bestModel] },
      }) + "\n";
      await mkdir(resultDir, { recursive: true });
      await writeFile(pathsPath, originalPaths, "utf8");
      await writeFile(decisionsPath, originalDecisions, "utf8");

      await expect(
        exportReverifiedTraining({
          context: {
            resultDir,
            reverifyDir: join(resultDir, "reverify-official"),
            bestModel,
            runJson: { runId: "run" },
            testCommandHash: "sha256:test",
          },
          records: new Map([["baseline", reverify(true, 0)]]),
        }),
      ).resolves.toMatchObject({ written: false, reason: "decision_candidates_invalid" });

      expect(await readFile(pathsPath, "utf8")).toBe(originalPaths);
      expect(await readFile(decisionsPath, "utf8")).toBe(originalDecisions);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("leaves path outcomes untouched when decisions.jsonl is unreadable", async () => {
    const dir = await mkdtemp(join(tmpdir(), "swebench-reverify-bad-decisions-"));
    try {
      const resultDir = join(dir, "result");
      const pathsPath = join(resultDir, "paths.jsonl");
      const decisionsPath = join(resultDir, "decisions.jsonl");
      const originalPaths = JSON.stringify({ pathId: "baseline", status: "completed", test: { passed: false, exitCode: 1 } }) + "\n";
      const unreadableDecisions = "{not-json}\n";
      await mkdir(resultDir, { recursive: true });
      await writeFile(pathsPath, originalPaths, "utf8");
      await writeFile(decisionsPath, unreadableDecisions, "utf8");

      await expect(
        exportReverifiedTraining({
          context: {
            resultDir,
            reverifyDir: join(resultDir, "reverify-official"),
            bestModel,
            runJson: { runId: "run" },
            testCommandHash: "sha256:test",
          },
          records: new Map([["baseline", reverify(true, 0)]]),
        }),
      ).resolves.toMatchObject({ written: false, reason: "decisions_file_unreadable" });

      expect(await readFile(pathsPath, "utf8")).toBe(originalPaths);
      expect(await readFile(decisionsPath, "utf8")).toBe(unreadableDecisions);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });
});

function reverify(testsPassed: boolean, testExitCode: number): ReverifyRecordForRelabel {
  return { status: testsPassed ? "passed" : "failed", testsPassed, testExitCode };
}

async function writeGzipJson(path: string, value: unknown): Promise<void> {
  await writeFile(path, gzipSync(Buffer.from(`${JSON.stringify(value, null, 2)}\n`, "utf8")));
}

async function readGzipJson(path: string): Promise<unknown> {
  return JSON.parse(gunzipSync(await readFile(path)).toString("utf8")) as unknown;
}

async function readJsonl(path: string): Promise<unknown[]> {
  return (await readFile(path, "utf8")).trim().split("\n").map((line) => JSON.parse(line) as unknown);
}

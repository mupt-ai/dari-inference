import { existsSync } from "node:fs";
import { mkdir, readFile, rm, mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { initializeTreeSearchArtifacts, relativeContextPath, writeDecisionArtifacts, writeTrajectoryArtifacts } from "./treeArtifacts.js";
import { buildDecisionRecords } from "./decisions.js";
import type { RunTrajectoryResult } from "./trajectoryTypes.js";

let outDir: string;

beforeEach(async () => {
  outDir = await mkdtemp(join(tmpdir(), "llm-router-tree-artifacts-test-"));
});

afterEach(async () => {
  await rm(outDir, { recursive: true, force: true });
});

describe("collection artifacts", () => {
  it("writes a gzipped raw context artifact per turn without embedded routing labels", async () => {
    const artifacts = await initializeTreeSearchArtifacts({ outDir });
    const result = trajectoryResult();

    await writeTrajectoryArtifacts(artifacts, [result]);

    const [turn] = await readJsonl(join(outDir, "turns.jsonl"));
    const contextPath = relativeContextPath("baseline", 1);
    expect(turn).toMatchObject({
      pathId: "baseline",
      turn: 1,
      contextPath,
      contextArtifactPath: contextPath,
    });

    const context = await readGzipJson(join(outDir, contextPath));
    expect(context).toMatchObject({
      kind: "sandbox_turn_raw_context",
      runId: "run-1",
      taskId: "task-1",
      instanceId: "task-1",
      pathId: "baseline",
      trajectoryId: "baseline",
      turn: 1,
      parentSnapshot: "root-snapshot",
      snapshot: "turn-snapshot",
      model: { provider: "p", model: "best" },
      systemPrompt: "system prompt",
      availableTools: [{ name: "bash" }],
      messages: [{ role: "user", content: [{ type: "text", text: "fix it" }] }],
      assistantMessage: { role: "assistant", content: [{ type: "text", text: "done" }] },
      toolCallSummary: { toolCalls: 1, toolErrors: 0 },
    });
    expect(context).not.toHaveProperty("candidateOutcomes");
    expect(context).not.toHaveProperty("label");

    const staleContextPath = join(outDir, "contexts", "stale", "turn-001.json.gz");
    await mkdir(join(outDir, "contexts", "stale"), { recursive: true });
    await writeFile(staleContextPath, "stale", "utf8");

    await writeTrajectoryArtifacts(artifacts, [result]);
    expect(existsSync(staleContextPath)).toBe(false);
  });

  it("writes decisions.jsonl with suffix-owner labels derived from path outcomes", async () => {
    const artifacts = await initializeTreeSearchArtifacts({ outDir });
    const bestModel = { provider: "p", model: "best" };
    const cheapModel = { provider: "p", model: "cheap" };
    const decisions = buildDecisionRecords({
      task: { environment: "task_bundle", taskId: "task-1" },
      models: [cheapModel, bestModel],
      bestModel,
      decisionTurns: [1],
      pathOutcomes: new Map([
        ["baseline", { status: "completed", test: { passed: true, exitCode: 0 } }],
        ["branch-turn-001--p--cheap", { status: "completed", test: { passed: false, exitCode: 1 } }],
      ]),
    });
    await writeDecisionArtifacts(artifacts, decisions);

    const [decision] = await readJsonl(join(outDir, "decisions.jsonl"));
    expect(decision).toMatchObject({
      kind: "router_decision",
      decisionId: "task-1--turn-001",
      pathId: "baseline",
      turn: 1,
      contextPath: relativeContextPath("baseline", 1),
      rolloutPolicy: "suffix_owner",
      candidates: [
        { model: cheapModel, pathId: "branch-turn-001--p--cheap" },
        { model: bestModel, pathId: "baseline" },
      ],
      label: {
        labelStatus: "usable",
        passingModels: [bestModel],
        failingModels: [cheapModel],
        preferredModel: bestModel,
        preferenceRule: "first_passing_model_order",
      },
    });
  });

  it("marks branch path rows with the suffix-owner rollout policy", async () => {
    const artifacts = await initializeTreeSearchArtifacts({ outDir });
    const baseline = trajectoryResult();
    const branch = trajectoryResult();
    branch.record = {
      ...branch.record,
      trajectoryId: "branch-turn-001--p--cheap",
      policy: "suffix_owner",
      substitutionTurnIndex: 0,
      substitutionModel: { provider: "p", model: "cheap" },
      testsPassed: false,
      testExitCode: 1,
    };
    branch.steps = [];
    await writeTrajectoryArtifacts(artifacts, [baseline, branch]);

    const rows = await readJsonl(join(outDir, "paths.jsonl"));
    expect(rows[0]).toMatchObject({ pathId: "baseline", pathType: "baseline" });
    expect(rows[0]).not.toHaveProperty("rolloutPolicy");
    expect(rows[1]).toMatchObject({
      pathId: "branch-turn-001--p--cheap",
      pathType: "substitution",
      rolloutPolicy: "suffix_owner",
      branchFromTurn: 1,
      branchModel: { provider: "p", model: "cheap" },
    });
  });

  it("sanitizes dangerous context path segments", () => {
    expect(relativeContextPath("..", 1)).toBe("contexts/_/turn-001.json.gz");
    expect(relativeContextPath(".", 1)).toBe("contexts/_/turn-001.json.gz");
    expect(relativeContextPath("safe/../../path", 1)).toBe("contexts/safe_.._.._path/turn-001.json.gz");
  });
});

async function readJsonl(path: string): Promise<any[]> {
  return (await readFile(path, "utf8"))
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

async function readGzipJson(path: string): Promise<any> {
  return JSON.parse(gunzipSync(await readFile(path)).toString("utf8"));
}

function trajectoryResult(): RunTrajectoryResult {
  return {
    record: {
      schemaVersion: 1,
      kind: "sandbox_trajectory",
      runId: "run-1",
      task: { environment: "swebench_verified", taskId: "task-1" },
      trajectoryId: "baseline",
      policy: "baseline",
      status: "completed",
      startSnapshotId: "root-snapshot",
      finalSnapshotId: "turn-snapshot",
      turns: 1,
      modelCalls: 1,
      bestModel: { provider: "p", model: "best" },
      testsPassed: true,
      testExitCode: 0,
      durationMs: 10,
    },
    preTurnSnapshots: [{ snapshotId: "root-snapshot", depth: 0 }],
    steps: [
      {
        input: {
          systemPrompt: "system prompt",
          messages: [{ role: "user", content: [{ type: "text", text: "fix it" }] } as any],
          availableTools: [{ name: "bash" }],
        },
        assistantMessage: { role: "assistant", content: [{ type: "text", text: "done" }] } as any,
        turn: {
          schemaVersion: 1,
          kind: "sandbox_turn",
          runId: "run-1",
          task: { environment: "swebench_verified", taskId: "task-1" },
          trajectoryId: "baseline",
          policy: "baseline",
          turnIndex: 0,
          depth: 1,
          parentSnapshotId: "root-snapshot",
          snapshotId: "turn-snapshot",
          model: { provider: "p", model: "best" },
          terminal: true,
          stopReason: "tool_calls",
          toolCallCount: 1,
          toolErrorCount: 0,
          durationMs: 5,
          artifactDir: join(outDir, "debug", "paths", "baseline", "turn-001"),
          eventsPath: join(outDir, "debug", "paths", "baseline", "turn-001", "events.jsonl"),
          tracePath: join(outDir, "debug", "paths", "baseline", "turn-001", "trace.json"),
        },
        firstStepStatus: "ok",
      },
    ],
    turnCount: 1,
  };
}

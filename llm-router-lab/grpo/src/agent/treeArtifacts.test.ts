import { existsSync } from "node:fs";
import { mkdir, readFile, rm, mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { initializeTreeSearchArtifacts, relativeContextPath, writeTrajectoryArtifacts } from "./treeArtifacts.js";
import type { RunTrajectoryResult } from "./trajectoryTypes.js";

let outDir: string;

beforeEach(async () => {
  outDir = await mkdtemp(join(tmpdir(), "llm-router-tree-artifacts-test-"));
});

afterEach(async () => {
  await rm(outDir, { recursive: true, force: true });
});

describe("GRPO trajectory artifacts", () => {
  it("writes a gzipped raw context artifact per turn without embedded routing labels", async () => {
    const artifacts = await initializeTreeSearchArtifacts({ outDir });
    const result = trajectoryResult();

    await writeTrajectoryArtifacts(artifacts, [result]);

    const [turn] = await readJsonl(join(outDir, "turns.jsonl"));
    const contextPath = relativeContextPath("rollout-001", 1);
    expect(turn).toMatchObject({
      pathId: "rollout-001",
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
      pathId: "rollout-001",
      trajectoryId: "rollout-001",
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
      trajectoryId: "rollout-001",
      policy: "grpo",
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
          trajectoryId: "rollout-001",
          policy: "grpo",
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
          artifactDir: join(outDir, "debug", "paths", "rollout-001", "turn-001"),
          eventsPath: join(outDir, "debug", "paths", "rollout-001", "turn-001", "events.jsonl"),
          tracePath: join(outDir, "debug", "paths", "rollout-001", "turn-001", "trace.json"),
        },
        firstStepStatus: "ok",
      },
    ],
    turnCount: 1,
  };
}

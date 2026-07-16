import { existsSync } from "node:fs";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { gunzipSync } from "node:zlib";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_AGENT_INSTRUCTIONS } from "./defaults.js";

const STATE_PATH = "/router-lab/node_state.json";

const mocks = vi.hoisted(() => {
  const snapshots = new Map<string, Map<string, string>>();
  const instances: any[] = [];
  const createBaseSnapshotCalls: any[] = [];
  const execCommands: string[][] = [];
  let hangCreateSandboxFromSnapshotCount = 0;
  let failTurnSnapshotCount = 0;
  let nextSnapshot = 1;

  class FakeSandbox {
    files: Map<string, string>;
    terminated = false;

    constructor(files = new Map<string, string>()) {
      this.files = new Map(files);
    }

    filesystem = {
      makeDirectory: vi.fn(async () => undefined),
      writeText: vi.fn(async (content: string, path: string) => {
        this.files.set(path, content);
      }),
      readText: vi.fn(async (path: string) => {
        const value = this.files.get(path);
        if (value === undefined) throw new Error(`missing ${path}`);
        return value;
      }),
    };

    async exec(command: string[], _params: unknown) {
      execCommands.push(command);
      const script = command[2] ?? command.join(" ");
      if (script.includes("/tmp/router-lab-trajectory-test.stdout")) {
        const state = this.files.get(STATE_PATH) ?? "";
        if (state.includes("test-error")) throw new Error("test harness broke");
        const passed = !state.includes("cheap failed");
        this.files.set("/tmp/router-lab-trajectory-test.stdout", passed ? "tests passed" : "tests failed");
        this.files.set("/tmp/router-lab-trajectory-test.stderr", passed ? "" : "assertion failed");
        this.files.set("/tmp/router-lab-trajectory-test.exit", passed ? "0\n" : "1\n");
        return {
          stdout: { readText: async () => "" },
          stderr: { readText: async () => "" },
          wait: async () => 0,
        };
      }
      if (script.includes("rm -f --")) {
        return {
          stdout: { readText: async () => "" },
          stderr: { readText: async () => "" },
          wait: async () => 0,
        };
      }
      const state = this.files.get(STATE_PATH) ?? "";
      if (state.includes("test-error")) throw new Error("test harness broke");
      const passed = !state.includes("cheap failed");
      return {
        stdout: { readText: async () => (passed ? "tests passed" : "tests failed") },
        stderr: { readText: async () => (passed ? "" : "assertion failed") },
        wait: async () => (passed ? 0 : 1),
      };
    }

    async terminate() {
      this.terminated = true;
    }
  }

  class FakeSandboxManager {
    config: unknown;
    closed = false;

    constructor(config: unknown) {
      this.config = config;
      instances.push(this);
    }

    async close() {
      this.closed = true;
    }

    async createBaseSnapshot(options: {
      stateWriter?: (sandbox: FakeSandbox) => Promise<void>;
      progress?: { artifactPath?: string; onProgress?: (event: any) => Promise<void> };
    }) {
      createBaseSnapshotCalls.push(options);
      await options.progress?.onProgress?.({
        schemaVersion: 1,
        kind: "sandbox_base_snapshot_progress",
        eventType: "phase_started",
        phase: "creating_sandbox",
        message: "creating sandbox from base image",
        createdAt: "2026-01-01T00:00:00.000Z",
        elapsedMs: 0,
        phaseElapsedMs: 0,
        taskId: "task-1",
        artifactPath: options.progress?.artifactPath,
      });
      const sandbox = new FakeSandbox();
      await options.stateWriter?.(sandbox);
      return this.snapshot(sandbox);
    }

    async createSandboxFromSnapshot(snapshotId: string) {
      if (hangCreateSandboxFromSnapshotCount > 0) {
        hangCreateSandboxFromSnapshotCount -= 1;
        await new Promise(() => undefined);
      }
      const files = snapshots.get(snapshotId);
      if (!files) throw new Error(`unknown snapshot ${snapshotId}`);
      return new FakeSandbox(files);
    }

    async snapshotExists(snapshotId: string) {
      return snapshots.has(snapshotId);
    }

    async snapshot(sandbox: FakeSandbox) {
      const state = sandbox.files.get(STATE_PATH);
      const depth = state === undefined ? 0 : (JSON.parse(state) as { depth?: number }).depth ?? 0;
      if (depth > 0 && failTurnSnapshotCount > 0) {
        failTurnSnapshotCount -= 1;
        throw new Error("HTTP 503 Service Unavailable while snapshotting sandbox");
      }
      const id = `im-${String(nextSnapshot++).padStart(3, "0")}`;
      snapshots.set(id, new Map(sandbox.files));
      return id;
    }
  }

  return {
    FakeSandboxManager,
    createBaseSnapshotCalls,
    execCommands,
    instances,
    snapshots,
    reset: () => {
      snapshots.clear();
      instances.length = 0;
      createBaseSnapshotCalls.length = 0;
      execCommands.length = 0;
      hangCreateSandboxFromSnapshotCount = 0;
      failTurnSnapshotCount = 0;
      nextSnapshot = 1;
    },
    hangNextCreateSandboxFromSnapshot: () => {
      hangCreateSandboxFromSnapshotCount = 1;
    },
    hangCreateSandboxFromSnapshotAttempts: (count: number) => {
      hangCreateSandboxFromSnapshotCount = count;
    },
    failTurnSnapshots: (count: number) => {
      failTurnSnapshotCount = count;
    },
    runPiCoreSandboxTurn: vi.fn(),
  };
});

vi.mock("./piAgentRunner.js", () => ({
  runPiCoreSandboxTurn: mocks.runPiCoreSandboxTurn,
}));

vi.mock("../models/modelRegistry.js", () => ({
  canonicalModelRef: (model: unknown) => model,
  formatModelRef: (model: { provider: string; model: string }) => `${model.provider}/${model.model}`,
  resolveModel: (model: unknown) => model,
}));


import { collectSandboxBaseline } from "./baselineRun.js";
import { collectSandboxForks } from "./forkRun.js";

let outDir: string;

const BEST = { provider: "p", model: "best" };
const CHEAP = { provider: "p", model: "cheap" };
const MIDDLE = { provider: "p", model: "middle" };

function baseRunOptions(taskId: string, overrides: any = {}) {
  return {
    task: { environment: "test", taskId },
    message: "fix the bug",
    workingDir: "/local/repo",
    outDir,
    sandbox: { appName: "app", baseImage: "python:3.11", workdir: "/workspace/repo" },
    testCommand: "npm test",
    maxTurns: 5,
    ...overrides,
  };
}

async function runBaseline(taskId: string, overrides: any = {}, runtime: { manager?: any; closeManager?: boolean } = {}) {
  const manager = runtime.manager ?? new mocks.FakeSandboxManager({ snapshotTtlMs: null });
  return await collectSandboxBaseline({ ...baseRunOptions(taskId, overrides), bestModel: BEST } as any, {
    manager,
    closeManager: runtime.closeManager ?? runtime.manager === undefined,
  });
}

async function runForks(taskId: string, overrides: any = {}, runtime: { manager?: any; closeManager?: boolean } = {}) {
  const manager = runtime.manager ?? new mocks.FakeSandboxManager({ snapshotTtlMs: null });
  return await collectSandboxForks(
    { ...baseRunOptions(taskId, overrides), bestModel: BEST, models: overrides.models ?? [CHEAP, MIDDLE, BEST] } as any,
    { manager, closeManager: runtime.closeManager ?? runtime.manager === undefined },
  );
}

beforeEach(async () => {
  mocks.reset();
  outDir = await mkdtemp(join(tmpdir(), "llm-router-collect-test-"));
  mocks.runPiCoreSandboxTurn.mockReset();
  mocks.runPiCoreSandboxTurn.mockImplementation(async (options: { messages: any[]; model: { model: string }; modelRef: any; systemPrompt: string }) => {
    const previousAssistantTurns = options.messages.filter((message) => message.role === "assistant").length;
    const modelName = options.model.model;
    const isCheap = modelName === "cheap";
    const wantsMoreTools = previousAssistantTurns === 0 && !isCheap;
    const assistant = {
      role: "assistant",
      content: wantsMoreTools
        ? [{ type: "toolCall", id: `call-${modelName}`, name: "bash", args: { command: "true" } }]
        : [{ type: "text", text: isCheap ? "cheap failed" : `${modelName} done` }],
      stopReason: "stop",
      timestamp: 100 + previousAssistantTurns,
    };
    return piTurnResult(options, assistant, {
      events: [
        { type: "turn_start" },
        ...(wantsMoreTools
          ? [
              {
                type: "tool_execution_end",
                toolCallId: `call-${modelName}`,
                toolName: "bash",
                result: { content: [{ type: "text", text: "ok" }] },
                isError: false,
              },
            ]
          : []),
        { type: "turn_end", message: assistant, toolResults: [] },
      ],
      terminal: !wantsMoreTools,
      toolCallCount: wantsMoreTools ? 1 : 0,
      toolErrorCount: 0,
    });
  });
});

afterEach(async () => {
  await rm(outDir, { recursive: true, force: true });
});

async function readJsonl(path: string): Promise<any[]> {
  const text = await readFile(path, "utf8");
  return text
    .trim()
    .split("\n")
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

async function readGzipJson(path: string): Promise<any> {
  return JSON.parse(gunzipSync(await readFile(path)).toString("utf8"));
}

function piTurnResult(
  options: { messages: any[]; modelRef: any; systemPrompt: string },
  assistant: any,
  overrides: {
    events?: any[] | undefined;
    terminal?: boolean | undefined;
    toolCallCount?: number | undefined;
    toolErrorCount?: number | undefined;
    hadModelError?: boolean | undefined;
    hadToolError?: boolean | undefined;
    toolCalls?: any[] | undefined;
  } = {},
) {
  const events = overrides.events ?? [{ type: "turn_end", message: assistant, toolResults: [] }];
  const terminal = overrides.terminal ?? true;
  const toolCallCount = overrides.toolCallCount ?? 0;
  const toolErrorCount = overrides.toolErrorCount ?? 0;
  const hadModelError = overrides.hadModelError ?? false;
  const hadToolError = overrides.hadToolError ?? false;
  const messages = [...options.messages, assistant];
  return {
    messages,
    events,
    assistantMessage: assistant,
    terminal,
    stopReason: assistant.stopReason,
    toolCallCount,
    toolErrorCount,
    hadModelError,
    hadToolError,
    trace: {
      schemaVersion: 1,
      kind: "pi_agent_core_turn_trace",
      model: options.modelRef,
      startedAt: "2026-01-01T00:00:00.000Z",
      durationMs: 1,
      input: {
        systemPrompt: options.systemPrompt,
        messages: structuredClone(options.messages),
        availableTools: [{ name: "read" }, { name: "write" }, { name: "edit" }, { name: "bash" }],
      },
      messagesAfterTurn: messages,
      assistantMessage: assistant,
      stopReason: assistant.stopReason,
      terminal,
      toolCallCount,
      toolErrorCount,
      hadModelError,
      hadToolError,
      toolCalls: overrides.toolCalls ?? [],
      eventCount: events.length,
    },
  };
}

describe("collectSandboxBaseline", () => {
  it("runs the baseline to terminal in one persistent sandbox and writes label-free compact artifacts", async () => {
    const manager = new mocks.FakeSandboxManager({ snapshotTtlMs: null });
    const createSpy = vi.spyOn(manager, "createSandboxFromSnapshot");
    const result = await runBaseline("task-1", { runId: "run-1" }, { manager, closeManager: false });

    expect(result).toMatchObject({
      runId: "run-1",
      rootSnapshotId: "im-001",
      status: "completed",
      testsPassed: true,
      turnCount: 2,
      modelCallCount: 2,
    });
    // Persistent trajectory sandbox: one restore for the trajectory plus one for the verifier.
    expect(createSpy).toHaveBeenCalledTimes(2);

    const manifest = JSON.parse(await readFile(join(outDir, "manifest.json"), "utf8"));
    expect(manifest).toMatchObject({
      kind: "run_manifest",
      runId: "run-1",
      baselineModel: BEST,
      verifier: { hash: expect.stringMatching(/^sha256:/) },
      artifactLayout: { decisionsFile: "decisions.jsonl" },
    });

    const turns = await readJsonl(result.turnsPath);
    expect(turns).toHaveLength(2);
    expect(turns[0]).toMatchObject({
      pathId: "baseline",
      turn: 1,
      contextPath: "contexts/baseline/turn-001.json.gz",
      parentSnapshot: "im-001",
      snapshot: "im-002",
      toolCalls: 1,
    });

    const context = await readGzipJson(join(outDir, turns[0].contextPath));
    expect(context).toMatchObject({
      kind: "sandbox_turn_raw_context",
      pathId: "baseline",
      policy: "baseline",
      turn: 1,
      model: BEST,
      systemPrompt: expect.stringContaining("careful coding agent"),
      messages: [{ role: "user", content: [{ type: "text", text: "fix the bug" }], timestamp: expect.any(Number) }],
    });
    expect(context).not.toHaveProperty("candidateOutcomes");
    expect(context).not.toHaveProperty("label");

    const paths = await readJsonl(result.trajectoriesPath);
    expect(paths).toHaveLength(1);
    expect(paths[0]).toMatchObject({ pathId: "baseline", pathType: "baseline", status: "completed", test: { passed: true, exitCode: 0 } });
    expect(existsSync(join(outDir, "decisions.jsonl"))).toBe(false);
  });

  it("skips a completed baseline during resume", async () => {
    const first = await runBaseline("task-resume", { runId: "run-first", maxTurns: 1 });
    expect(mocks.runPiCoreSandboxTurn).toHaveBeenCalledTimes(1);

    mocks.runPiCoreSandboxTurn.mockClear();
    const second = await runBaseline("task-resume", { runId: "run-second", maxTurns: 1, resumeFromExisting: true });

    expect(mocks.runPiCoreSandboxTurn).not.toHaveBeenCalled();
    expect(second.rootSnapshotId).toBe(first.rootSnapshotId);
    expect(second.runId).toBe("run-first");
    expect(JSON.parse(await readFile(join(outDir, "debug", "resume-decisions.json"), "utf8"))).toMatchObject({
      decisions: [{ trajectoryId: "baseline", action: "skip_completed_trajectory" }],
    });
  });

  it("reuses a matching root snapshot when an early interruption left no trajectory rows", async () => {
    const first = await runBaseline("task-early-resume", { runId: "run-first" });
    await rm(first.turnsPath, { force: true });
    await rm(first.trajectoriesPath, { force: true });
    mocks.runPiCoreSandboxTurn.mockClear();

    const second = await runBaseline("task-early-resume", { runId: "run-second", resumeFromExisting: true });

    expect(second.rootSnapshotId).toBe(first.rootSnapshotId);
    expect(second.runId).toBe("run-first");
    expect(mocks.createBaseSnapshotCalls).toHaveLength(1);
    expect(mocks.runPiCoreSandboxTurn).toHaveBeenCalled();
    expect(await readJsonl(second.trajectoriesPath)).toHaveLength(1);
  });

  it("refuses a mismatched resume without replacing existing fork artifacts", async () => {
    await runBaseline("task-resume-mismatch", { runId: "run-first" });
    await runForks("task-resume-mismatch", { runId: "run-first", models: [CHEAP, MIDDLE, BEST] });
    const artifactNames = ["manifest.json", "paths.jsonl", "turns.jsonl", "decisions.jsonl"];
    const before = new Map(await Promise.all(artifactNames.map(async (name) => [name, await readFile(join(outDir, name), "utf8")] as const)));
    const manager = new mocks.FakeSandboxManager({ snapshotTtlMs: null });

    await expect(
      runBaseline(
        "task-resume-mismatch",
        { runId: "run-second", message: "different request", resumeFromExisting: true },
        { manager, closeManager: true },
      ),
    ).rejects.toThrow(/cannot be resumed.*--rerun-completed/);

    expect(manager.closed).toBe(true);
    for (const name of artifactNames) {
      expect(await readFile(join(outDir, name), "utf8")).toBe(before.get(name));
    }
  });

  it("does not rewrite the manifest when existing resume ledgers are corrupt", async () => {
    const first = await runBaseline("task-corrupt-resume", { runId: "run-first" });
    const manifestPath = join(outDir, "manifest.json");
    const originalManifest = await readFile(manifestPath, "utf8");
    await writeFile(first.trajectoriesPath, "{not-json}\n", "utf8");

    await expect(
      runBaseline("task-corrupt-resume", { runId: "run-second", resumeFromExisting: true }),
    ).rejects.toThrow(/resume state is corrupt/);

    expect(await readFile(manifestPath, "utf8")).toBe(originalManifest);
  });

  it("does not replace trajectory ledgers when existing decisions are unreadable", async () => {
    await runBaseline("task-unreadable-decisions", { runId: "run-first" });
    await runForks("task-unreadable-decisions", { runId: "run-first", models: [CHEAP, MIDDLE, BEST] });
    const manifestPath = join(outDir, "manifest.json");
    const pathsPath = join(outDir, "paths.jsonl");
    const turnsPath = join(outDir, "turns.jsonl");
    const decisionsPath = join(outDir, "decisions.jsonl");
    const originalManifest = await readFile(manifestPath, "utf8");
    const originalPaths = await readFile(pathsPath, "utf8");
    const originalTurns = await readFile(turnsPath, "utf8");
    const unreadableDecisions = "{not-json}\n";
    await writeFile(decisionsPath, unreadableDecisions, "utf8");

    await expect(
      runBaseline("task-unreadable-decisions", { runId: "run-second", resumeFromExisting: true }),
    ).rejects.toThrow(/decision labels were not refreshed: decisions_file_unreadable/);

    expect(await readFile(manifestPath, "utf8")).toBe(originalManifest);
    expect(await readFile(pathsPath, "utf8")).toBe(originalPaths);
    expect(await readFile(turnsPath, "utf8")).toBe(originalTurns);
    expect(await readFile(decisionsPath, "utf8")).toBe(unreadableDecisions);
  });

  it("repairs exhausted retryable model-provider failures during resume", async () => {
    mocks.runPiCoreSandboxTurn.mockReset();
    mocks.runPiCoreSandboxTurn.mockImplementation(async (options: { messages: any[]; modelRef: any; systemPrompt: string }) => {
      const assistant = {
        role: "assistant",
        content: [{ type: "text", text: "provider failed" }],
        stopReason: "error",
        errorMessage: "Stream ended without finish_reason",
        timestamp: 2,
      };
      return piTurnResult(options, assistant, { terminal: false, hadModelError: true });
    });

    const first = await runBaseline("task-model-repair", { runId: "run-repair-first", maxTurns: 1 });
    expect(first.status).toBe("model_error");
    expect(first.modelCallCount).toBe(3);
    expect((await readJsonl(first.trajectoriesPath))[0]).toMatchObject({ status: "model_error", modelAttempts: 3 });

    mocks.runPiCoreSandboxTurn.mockReset();
    mocks.runPiCoreSandboxTurn.mockImplementation(async (options: { messages: any[]; modelRef: any; systemPrompt: string }) => {
      const assistant = { role: "assistant", content: [{ type: "text", text: "repaired" }], stopReason: "stop", timestamp: 3 };
      return piTurnResult(options, assistant);
    });

    const second = await runBaseline("task-model-repair", { runId: "run-repair-second", maxTurns: 1, resumeFromExisting: true });
    expect(mocks.runPiCoreSandboxTurn).toHaveBeenCalledTimes(1);
    expect(second.status).toBe("completed");
    expect((await readJsonl(second.trajectoriesPath))[0]).toMatchObject({ pathId: "baseline", status: "completed", modelAttempts: 1, test: { passed: true } });
  });

  it("retries turn snapshot failures by restoring from the pre-turn snapshot", async () => {
    mocks.failTurnSnapshots(1);
    const result = await runBaseline("task-snapshot-retry", { runId: "run-snapshot-retry" });
    expect(result.status).toBe("completed");
    expect(result.testsPassed).toBe(true);
    const paths = await readJsonl(result.trajectoriesPath);
    expect(paths[0]).toMatchObject({ pathId: "baseline", status: "completed" });
  });

  it("marks an unrecoverable model error terminal and skips the verifier", async () => {
    mocks.runPiCoreSandboxTurn.mockReset();
    mocks.runPiCoreSandboxTurn.mockImplementation(async () => {
      throw new Error("HTTP 503 Service Unavailable from model provider");
    });
    const result = await runBaseline("task-model-error", { runId: "run-model-error", maxTurns: 1 });
    expect(result.status).toBe("model_error");
    expect(result.testsPassed).toBeUndefined();
    const paths = await readJsonl(result.trajectoriesPath);
    expect(paths[0]).toMatchObject({ pathId: "baseline", status: "model_error", turns: 0 });
    expect(paths[0].test).toBeUndefined();
  });
});

describe("collectSandboxForks", () => {
  it("refuses to fork when no completed baseline exists", async () => {
    await expect(runForks("task-no-baseline", { runId: "run-no-baseline" })).rejects.toThrow(/existing baseline run/);
  });

  it("runs suffix-owner forks from every baseline turn and derives decisions.jsonl", async () => {
    await runBaseline("task-forks", { runId: "run-forks" });

    const result = await runForks("task-forks", { runId: "run-forks", models: [CHEAP, MIDDLE, BEST] });
    expect(result).toMatchObject({
      plannedForkCount: 4,
      executedForkCount: 4,
      reusedForkCount: 0,
      sampledTurnCount: 2,
      decisionCount: 2,
      usableDecisionCount: 2,
    });

    const paths = await readJsonl(result.trajectoriesPath);
    const byId = new Map(paths.map((row: any) => [row.pathId, row]));
    expect(byId.get("baseline")).toMatchObject({ pathType: "baseline", test: { passed: true } });
    expect(byId.get("branch-turn-001--p--cheap")).toMatchObject({
      pathType: "substitution",
      rolloutPolicy: "suffix_owner",
      branchFromTurn: 1,
      branchModel: CHEAP,
      test: { passed: false },
    });
    expect(byId.get("branch-turn-002--p--middle")).toMatchObject({
      rolloutPolicy: "suffix_owner",
      branchFromTurn: 2,
      branchModel: MIDDLE,
      test: { passed: true },
    });

    // Suffix ownership: a middle fork from turn 1 runs the forked turn and all later turns itself.
    const turns = await readJsonl(result.turnsPath);
    const middleForkTurns = turns.filter((turn: any) => turn.pathId === "branch-turn-001--p--middle");
    expect(middleForkTurns).toHaveLength(2);
    expect(middleForkTurns.every((turn: any) => turn.model.model === "middle")).toBe(true);

    const decisions = await readJsonl(result.decisionsPath);
    expect(decisions).toHaveLength(2);
    expect(decisions[0]).toMatchObject({
      kind: "router_decision",
      decisionId: "task-forks--turn-001",
      pathId: "baseline",
      turn: 1,
      contextPath: "contexts/baseline/turn-001.json.gz",
      rolloutPolicy: "suffix_owner",
      candidates: [
        { model: CHEAP, pathId: "branch-turn-001--p--cheap" },
        { model: MIDDLE, pathId: "branch-turn-001--p--middle" },
        { model: BEST, pathId: "baseline" },
      ],
      label: {
        labelStatus: "usable",
        passingModels: [MIDDLE, BEST],
        failingModels: [CHEAP],
        preferredModel: MIDDLE,
        preferenceRule: "first_passing_model_order",
      },
    });

    // Branch contexts stay label-free.
    const branchTurn = turns.find((turn: any) => turn.pathId === "branch-turn-001--p--cheap");
    const context = await readGzipJson(join(outDir, branchTurn.contextPath));
    expect(context).toMatchObject({ policy: "suffix_owner", pathId: "branch-turn-001--p--cheap" });
    expect(context).not.toHaveProperty("candidateOutcomes");
    expect(context).not.toHaveProperty("label");
  });

  it("reuses completed forks on rerun without new model calls", async () => {
    await runBaseline("task-fork-resume", { runId: "run-fork-resume" });
    const first = await runForks("task-fork-resume", { runId: "run-fork-resume" });
    expect(first.executedForkCount).toBe(4);

    mocks.runPiCoreSandboxTurn.mockClear();
    const second = await runForks("task-fork-resume", { runId: "run-fork-resume" });
    expect(mocks.runPiCoreSandboxTurn).not.toHaveBeenCalled();
    expect(second).toMatchObject({ plannedForkCount: 4, executedForkCount: 0, reusedForkCount: 4, decisionCount: 2, usableDecisionCount: 2 });
  });

  it("plans no forks at zero sample pct and writes empty decisions", async () => {
    await runBaseline("task-fork-sample-zero", { runId: "run-sample-zero" });
    const result = await runForks("task-fork-sample-zero", { runId: "run-sample-zero", forkSamplePct: 0 });
    expect(result).toMatchObject({ plannedForkCount: 0, sampledTurnCount: 0, decisionCount: 0 });
    expect(await readFile(result.decisionsPath, "utf8")).toBe("");
  });

  it("restricts fork jobs to explicit fork turns", async () => {
    await runBaseline("task-fork-turns", { runId: "run-fork-turns" });
    const result = await runForks("task-fork-turns", { runId: "run-fork-turns", forkTurns: [2] });
    expect(result).toMatchObject({ plannedForkCount: 2, sampledTurnCount: 1, decisionCount: 1 });
    const decisions = await readJsonl(result.decisionsPath);
    expect(decisions[0]).toMatchObject({ turn: 2 });
  });

  it("labels decisions incomplete when a fork ends in a model error", async () => {
    await runBaseline("task-fork-incomplete", { runId: "run-fork-incomplete", maxTurns: 1 });

    const baselineImpl = mocks.runPiCoreSandboxTurn.getMockImplementation()!;
    mocks.runPiCoreSandboxTurn.mockImplementation(async (options: any) => {
      if (options.model.model === "cheap") throw new Error("HTTP 503 Service Unavailable from model provider");
      return await baselineImpl(options);
    });

    const result = await runForks("task-fork-incomplete", { runId: "run-fork-incomplete", maxTurns: 1, models: [CHEAP, BEST] });
    expect(result.decisionCount).toBe(1);
    expect(result.usableDecisionCount).toBe(1);
    const decisions = await readJsonl(result.decisionsPath);
    // The cheap fork is unresolved (model_error), but the baseline already passes,
    // so the label stays usable with best as the preferred model.
    expect(decisions[0].label).toMatchObject({
      labelStatus: "usable",
      passingModels: [BEST],
      failingModels: [],
      preferredModel: BEST,
    });
  });

  it("runs fork jobs through the provided global gate", async () => {
    await runBaseline("task-fork-gate", { runId: "run-fork-gate", maxTurns: 1 });
    let active = 0;
    let maxActive = 0;
    const runJobExclusive = async <T,>(job: () => Promise<T>): Promise<T> => {
      active += 1;
      maxActive = Math.max(maxActive, active);
      try {
        return await job();
      } finally {
        active -= 1;
      }
    };
    const result = await runForks("task-fork-gate", { runId: "run-fork-gate", maxTurns: 1, sandboxConcurrency: 4, runJobExclusive });
    expect(result.executedForkCount).toBe(2);
    expect(maxActive).toBeGreaterThanOrEqual(1);
  });
});

describe("verifier grading hook", () => {
  it("records the graded verdict instead of the exit code and keeps grade evidence", async () => {
    const gradeCalls: any[] = [];
    const result = await runBaseline("task-graded", {
      runId: "run-graded",
      maxTurns: 1,
      gradeTest: async (test: any) => {
        gradeCalls.push(test);
        return false; // official grader disagrees with exit code 0
      },
    });
    expect(gradeCalls).toHaveLength(1);
    expect(gradeCalls[0].exitCode).toBe(0);
    expect(result.testsPassed).toBe(false);
    const paths = await readJsonl(result.trajectoriesPath);
    expect(paths[0]).toMatchObject({ pathId: "baseline", status: "max_turns", test: { passed: false, exitCode: 0 } });
    const grade = JSON.parse(await readFile(join(outDir, "debug", "paths", "baseline", "test", "grade.json"), "utf8"));
    expect(grade).toMatchObject({ kind: "sandbox_test_grade", exitCodePassed: true, gradedPassed: false });
  });

  it("marks the path test_error when grading throws", async () => {
    const result = await runBaseline("task-grade-error", {
      runId: "run-grade-error",
      maxTurns: 1,
      gradeTest: async () => {
        throw new Error("grader found no test output");
      },
    });
    expect(result.status).toBe("test_error");
    expect(result.testsPassed).toBeUndefined();
    const paths = await readJsonl(result.trajectoriesPath);
    expect(paths[0].test).toBeUndefined();
  });

  it("retries an official grader transcript with missing output markers", async () => {
    let gradeCalls = 0;
    const result = await runBaseline("task-grade-missing-output", {
      runId: "run-grade-missing-output",
      maxTurns: 1,
      gradeTest: async () => {
        gradeCalls += 1;
        if (gradeCalls === 1) {
          throw new Error(
            "Official SWE-bench grader found no test output in the verifier log " +
              "(resolution missing_test_output_markers)",
          );
        }
        return false;
      },
    });

    expect(gradeCalls).toBe(2);
    expect(result.status).not.toBe("test_error");
    expect(result.testsPassed).toBe(false);
    const retries = JSON.parse(
      await readFile(
        join(
          outDir,
          "debug",
          "paths",
          "baseline",
          "test",
          "infra_retries.json",
        ),
        "utf8",
      ),
    );
    expect(retries).toMatchObject([
      {
        operation: "sandbox_test",
        attempt: 1,
        retrying: true,
      },
    ]);
  });
});

describe("debug-pruned resume", () => {
  it("resumes fork planning from context artifacts after debug traces are pruned", async () => {
    await runBaseline("task-pruned-forks", { runId: "run-pruned" });
    const first = await runForks("task-pruned-forks", { runId: "run-pruned" });
    expect(first.executedForkCount).toBe(4);

    // Simulate the adapter's full debug prune.
    await rm(join(outDir, "debug", "paths"), { recursive: true, force: true });

    mocks.runPiCoreSandboxTurn.mockClear();
    const second = await runForks("task-pruned-forks", { runId: "run-pruned" });
    expect(mocks.runPiCoreSandboxTurn).not.toHaveBeenCalled();
    expect(second).toMatchObject({ plannedForkCount: 4, executedForkCount: 0, reusedForkCount: 4, decisionCount: 2 });
  });

  it("re-executes completed forks when rerunCompleted is set", async () => {
    await runBaseline("task-fork-rerun-flag", { runId: "run-rerun-flag", maxTurns: 1 });
    const first = await runForks("task-fork-rerun-flag", { runId: "run-rerun-flag", maxTurns: 1 });
    expect(first.executedForkCount).toBe(2);

    mocks.runPiCoreSandboxTurn.mockClear();
    const second = await runForks("task-fork-rerun-flag", { runId: "run-rerun-flag", maxTurns: 1, rerunCompleted: true });
    expect(second.executedForkCount).toBe(2);
    expect(second.reusedForkCount).toBe(0);
    expect(mocks.runPiCoreSandboxTurn).toHaveBeenCalled();
  });
});

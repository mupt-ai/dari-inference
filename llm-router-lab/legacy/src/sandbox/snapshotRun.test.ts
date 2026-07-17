import { existsSync } from "node:fs";
import { mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  SNAPSHOT_RUN_MANIFEST_FILE,
  SNAPSHOT_RUN_SANDBOX_FILE,
  SNAPSHOT_RUN_SNAPSHOTS_FILE,
  SNAPSHOT_RUN_STEPS_FILE,
  SNAPSHOT_RUN_SUMMARY_FILE,
  runSnapshotTask,
  stepDirName,
  type SnapshotRunProgressEvent,
  type SnapshotRunSandboxManager,
} from "./snapshotRun.js";
import type { SandboxHandle } from "./runtime.js";

interface FakeExecResult {
  stdout?: string;
  stderr?: string;
  exitCode?: number;
  throws?: Error;
}

function fakeSandbox(
  results: FakeExecResult[],
  sandboxId = "sb-test-1",
  options: { terminateBehavior?: "ok" | "throws" | "hangs" } = {},
): { handle: SandboxHandle; commands: string[]; terminated: () => boolean } {
  let callIndex = 0;
  let terminated = false;
  const commands: string[] = [];
  const handle = {
    sandboxId,
    filesystem: {} as SandboxHandle["filesystem"],
    exec: async (command: string[]) => {
      commands.push(command[2] ?? command.join(" "));
      const result = results[Math.min(callIndex, results.length - 1)] ?? {};
      callIndex += 1;
      if (result.throws !== undefined) throw result.throws;
      return {
        stdout: { readText: async () => result.stdout ?? "" },
        stderr: { readText: async () => result.stderr ?? "" },
        wait: async () => result.exitCode ?? 0,
      };
    },
    terminate: async () => {
      if (options.terminateBehavior === "throws") throw new Error("terminate rejected");
      if (options.terminateBehavior === "hangs") await new Promise(() => undefined);
      terminated = true;
    },
  } as unknown as SandboxHandle;
  return { handle, commands, terminated: () => terminated };
}

function fakeManager(
  sandbox: SandboxHandle,
  options: { snapshotError?: Error; snapshotErrorOnCall?: number } = {},
): SnapshotRunSandboxManager & {
  baseImageCreations: number;
  snapshotCreations: string[];
  snapshotCalls: number;
} {
  return {
    baseImageCreations: 0,
    snapshotCreations: [],
    snapshotCalls: 0,
    async createSandboxFromBaseImage() {
      this.baseImageCreations += 1;
      return sandbox;
    },
    async createSandboxFromSnapshot(snapshotId: string) {
      this.snapshotCreations.push(snapshotId);
      return sandbox;
    },
    async snapshot() {
      this.snapshotCalls += 1;
      if (options.snapshotError !== undefined && (options.snapshotErrorOnCall === undefined || options.snapshotErrorOnCall === this.snapshotCalls)) {
        throw options.snapshotError;
      }
      return `snap-${this.snapshotCalls}`;
    },
  };
}

function failingCreationManager(): SnapshotRunSandboxManager {
  return {
    createSandboxFromBaseImage: async () => {
      throw new Error("no capacity");
    },
    createSandboxFromSnapshot: async () => {
      throw new Error("unreachable");
    },
    snapshot: async () => "unreachable",
  };
}

async function readJsonl(path: string): Promise<Array<Record<string, unknown>>> {
  const text = await readFile(path, "utf8");
  return text
    .split("\n")
    .filter(Boolean)
    .map((line) => JSON.parse(line) as Record<string, unknown>);
}

async function readJson(path: string): Promise<Record<string, unknown>> {
  return JSON.parse(await readFile(path, "utf8")) as Record<string, unknown>;
}

describe("runSnapshotTask", () => {
  let outDir: string;

  beforeEach(async () => {
    outDir = await mkdtemp(join(tmpdir(), "snapshot-run-test-"));
  });

  afterEach(async () => {
    await rm(outDir, { recursive: true, force: true });
  });

  it("runs steps in order, snapshots after each step, and cleans up by default", async () => {
    const { handle, commands, terminated } = fakeSandbox([{ stdout: "ok" }]);
    const manager = fakeManager(handle);
    const events: SnapshotRunProgressEvent[] = [];

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment", image: "python:3.11-slim" },
      steps: [
        { name: "install", command: "pip install -r requirements.txt" },
        { name: "test", command: "pytest -x" },
      ],
      workdir: "/repo",
      outDir,
      runId: "snapshot_run_test",
      onProgress: (event) => {
        events.push(event);
      },
    });

    expect(result.status).toBe("completed");
    expect(result.stepsCompleted).toBe(2);
    expect(result.snapshotCount).toBe(2);
    expect(result.lastSnapshotId).toBe("snap-2");
    expect(result.keptOpen).toBe(false);
    expect(result.sandboxId).toBe("sb-test-1");
    expect(manager.baseImageCreations).toBe(1);
    expect(commands).toEqual(["pip install -r requirements.txt", "pytest -x"]);
    expect(terminated()).toBe(true);

    const snapshots = await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE));
    expect(snapshots.map((record) => [record.order, record.stepIndex, record.stepName, record.snapshotId])).toEqual([
      [1, 0, "install", "snap-1"],
      [2, 1, "test", "snap-2"],
    ]);

    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.map((record) => record.event)).toEqual([
      "step_started",
      "step_completed",
      "snapshot_created",
      "step_started",
      "step_completed",
      "snapshot_created",
    ]);

    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.keptOpen).toBe(false);
    expect(sandboxRecord.terminated).toBe(true);
    expect(sandboxRecord.sandboxId).toBe("sb-test-1");

    const summary = await readJson(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE));
    expect(summary.status).toBe("completed");
    expect(summary.snapshotCount).toBe(2);

    const manifest = await readJson(join(outDir, SNAPSHOT_RUN_MANIFEST_FILE));
    expect(manifest.runId).toBe("snapshot_run_test");
    expect(manifest.snapshotEveryStep).toBe(true);
    expect(manifest.startState).toEqual({ kind: "base_environment", image: "python:3.11-slim" });

    const stdout = await readFile(join(outDir, "steps", "step-001-install", "stdout.txt"), "utf8");
    expect(stdout).toBe("ok");
    expect(events.at(-1)?.phase).toBe("completed");
  });

  it("keeps the sandbox open when keepSandboxOpen is set", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
      keepSandboxOpen: true,
    });

    expect(result.status).toBe("completed");
    expect(result.keptOpen).toBe(true);
    expect(terminated()).toBe(false);
    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.keptOpen).toBe(true);
    expect(sandboxRecord.terminated).toBe(false);
    expect(String(sandboxRecord.note)).toContain("manual inspection");
  });

  it("starts from an existing snapshot start state", async () => {
    const { handle } = fakeSandbox([{}]);
    const manager = fakeManager(handle);

    await runSnapshotTask({
      manager,
      startState: { kind: "snapshot", snapshotId: "im-abc123" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });

    expect(manager.snapshotCreations).toEqual(["im-abc123"]);
    expect(manager.baseImageCreations).toBe(0);
  });

  it("persists partial progress and stops on a failing step", async () => {
    const { handle, terminated } = fakeSandbox([{ exitCode: 0 }, { exitCode: 2, stderr: "boom" }]);
    const manager = fakeManager(handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [
        { name: "ok-step", command: "true" },
        { name: "bad-step", command: "false" },
        { name: "never-runs", command: "echo nope" },
      ],
      workdir: "/repo",
      outDir,
    });

    expect(result.status).toBe("failed");
    expect(result.stepsCompleted).toBe(1);
    expect(result.snapshotCount).toBe(1);
    expect(result.error?.message).toContain("bad-step");
    expect(terminated()).toBe(true);

    const snapshots = await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE));
    expect(snapshots).toHaveLength(1);
    expect(snapshots[0]?.snapshotId).toBe("snap-1");

    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.map((record) => record.event)).toEqual(["step_started", "step_completed", "snapshot_created", "step_started", "step_failed"]);

    const summary = await readJson(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE));
    expect(summary.status).toBe("failed");
    expect(summary.stepsCompleted).toBe(1);

    const stderr = await readFile(join(outDir, "steps", "step-002-bad-step", "stderr.txt"), "utf8");
    expect(stderr).toBe("boom");
  });

  it("keeps the sandbox open on failure too when requested", async () => {
    const { handle, terminated } = fakeSandbox([{ throws: new Error("exec transport died") }]);
    const manager = fakeManager(handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "explode", command: "boom" }],
      workdir: "/repo",
      outDir,
      keepSandboxOpen: true,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("exec transport died");
    expect(terminated()).toBe(false);
    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.keptOpen).toBe(true);

    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.map((record) => record.event)).toEqual(["step_started", "step_failed"]);
    expect(stepEvents[1]?.errorMessage).toContain("exec transport died");
  });

  it("skips per-step snapshots when snapshotEveryStep is false", async () => {
    const { handle } = fakeSandbox([{}]);
    const manager = fakeManager(handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
      snapshotEveryStep: false,
    });

    expect(result.snapshotCount).toBe(0);
    expect(manager.snapshotCalls).toBe(0);
    expect(await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE))).toEqual([]);
  });

  it("starts a reused out dir with fresh event logs", async () => {
    const first = fakeSandbox([{}]);
    await runSnapshotTask({
      manager: fakeManager(first.handle),
      startState: { kind: "base_environment" },
      steps: [
        { name: "one", command: "true" },
        { name: "two", command: "true" },
      ],
      workdir: "/repo",
      outDir,
    });

    const second = fakeSandbox([{}]);
    await runSnapshotTask({
      manager: fakeManager(second.handle),
      startState: { kind: "base_environment" },
      steps: [{ name: "only", command: "true" }],
      workdir: "/repo",
      outDir,
    });

    const snapshots = await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE));
    expect(snapshots.map((record) => record.stepName)).toEqual(["only"]);
    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.filter((record) => record.event === "step_started").map((record) => record.stepName)).toEqual(["only"]);
    const stepDirs = await readdir(join(outDir, "steps"));
    expect(stepDirs.sort()).toEqual(["step-001-only"]);
  });

  it("preserves the sandbox when a completed step's snapshot fails", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle, { snapshotError: new Error("snapshot infra down") });

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [
        { name: "mutate", command: "true" },
        { name: "never-runs", command: "true" },
      ],
      workdir: "/repo",
      outDir,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("snapshot infra down");
    expect(result.keptOpen).toBe(true);
    expect(result.stepsCompleted).toBe(1);
    expect(result.snapshotCount).toBe(0);
    expect(result.unsnapshottedStep).toEqual({ stepIndex: 0, stepName: "mutate" });
    expect(terminated()).toBe(false);

    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.map((record) => record.event)).toEqual(["step_started", "step_completed", "snapshot_failed"]);

    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.keptOpen).toBe(true);
    expect(sandboxRecord.terminated).toBe(false);
    expect(String(sandboxRecord.note)).toContain("no snapshot of that state was recorded");
  });

  it("reports the last recorded snapshot plus the unsnapshotted step when a later snapshot fails", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle, { snapshotError: new Error("snapshot infra down"), snapshotErrorOnCall: 2 });

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [
        { name: "first", command: "true" },
        { name: "second", command: "true" },
      ],
      workdir: "/repo",
      outDir,
    });

    expect(result.status).toBe("failed");
    expect(result.stepsCompleted).toBe(2);
    expect(result.snapshotCount).toBe(1);
    // lastSnapshotId is the last durably recorded snapshot (a resume point),
    // and unsnapshottedStep flags that newer state exists only in the sandbox.
    expect(result.lastSnapshotId).toBe("snap-1");
    expect(result.unsnapshottedStep).toEqual({ stepIndex: 1, stepName: "second" });
    expect(result.keptOpen).toBe(true);
    expect(terminated()).toBe(false);

    const snapshots = await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE));
    expect(snapshots.map((record) => record.snapshotId)).toEqual(["snap-1"]);

    const summary = await readJson(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE));
    expect(summary.lastSnapshotId).toBe("snap-1");
    expect(summary.unsnapshottedStep).toEqual({ stepIndex: 1, stepName: "second" });
  });

  it("preserves the sandbox when recording step artifacts fails after a successful step", async () => {
    const { handle, terminated } = fakeSandbox([{ stdout: "ok" }]);
    const manager = fakeManager(handle);
    // now() call order: 1 = startedAt, 2 = step_started, 3 = step.json —
    // failing the third simulates an artifact-write failure after the step
    // already mutated the sandbox but before its snapshot was taken.
    let nowCalls = 0;
    const nowIso = () => {
      nowCalls += 1;
      if (nowCalls === 3) throw new Error("artifact disk full");
      return new Date().toISOString();
    };

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "mutate", command: "true" }],
      workdir: "/repo",
      outDir,
      nowIso,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("artifact disk full");
    expect(result.keptOpen).toBe(true);
    expect(result.unsnapshottedStep).toEqual({ stepIndex: 0, stepName: "mutate" });
    // The command itself exited 0, so it counts as completed even though its
    // bookkeeping failed; stepsCompleted must agree with unsnapshottedStep.
    expect(result.stepsCompleted).toBe(1);
    expect(terminated()).toBe(false);
    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.keptOpen).toBe(true);
  });

  it("clears a stale summary at run start so a rerun never reports the previous outcome", async () => {
    const first = fakeSandbox([{}]);
    await runSnapshotTask({
      manager: fakeManager(first.handle),
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });
    expect(existsSync(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE))).toBe(true);

    const second = fakeSandbox([{}]);
    let summaryExistedMidRun: boolean | undefined;
    await runSnapshotTask({
      manager: fakeManager(second.handle),
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
      onProgress: (event) => {
        if (event.phase === "running_step") summaryExistedMidRun = existsSync(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE));
      },
    });
    expect(summaryExistedMidRun).toBe(false);
  });

  it("warns about unsnapshotted state even when keepSandboxOpen was requested", async () => {
    const { handle } = fakeSandbox([{}]);
    const manager = fakeManager(handle, { snapshotError: new Error("snapshot infra down") });

    await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "mutate", command: "true" }],
      workdir: "/repo",
      outDir,
      keepSandboxOpen: true,
    });

    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(String(sandboxRecord.note)).toContain("no snapshot of that state was recorded");
  });

  it("does not count a snapshot whose record failed to persist", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle);
    // now() call order: 1 = startedAt, 2 = step_started, 3 = step.json,
    // 4 = step_completed, 5 = snapshot record — failing the fifth simulates
    // a snapshots.jsonl append failure after the provider snapshot succeeded.
    let nowCalls = 0;
    const nowIso = () => {
      nowCalls += 1;
      if (nowCalls === 5) throw new Error("snapshot log write failed");
      return new Date().toISOString();
    };

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "mutate", command: "true" }],
      workdir: "/repo",
      outDir,
      nowIso,
    });

    expect(result.status).toBe("failed");
    expect(manager.snapshotCalls).toBe(1);
    expect(result.snapshotCount).toBe(0);
    expect(result.lastSnapshotId).toBeUndefined();
    expect(result.unsnapshottedStep).toEqual({ stepIndex: 0, stepName: "mutate" });
    expect(result.keptOpen).toBe(true);
    expect(terminated()).toBe(false);
    expect(await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE))).toEqual([]);
  });

  it("keeps the original failure as the run error when logging it also fails", async () => {
    const { handle } = fakeSandbox([{}]);
    const manager = fakeManager(handle, { snapshotError: new Error("snapshot infra down") });
    // now() call order: 1 = startedAt, 2 = step_started, 3 = step.json,
    // 4 = step_completed, 5 = snapshot_failed record — failing the fifth
    // makes logging the snapshot failure itself throw.
    let nowCalls = 0;
    const nowIso = () => {
      nowCalls += 1;
      if (nowCalls === 5) throw new Error("log disk full");
      return new Date().toISOString();
    };

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "mutate", command: "true" }],
      workdir: "/repo",
      outDir,
      nowIso,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("snapshot infra down");
    const summary = await readJson(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE));
    expect((summary.error as Record<string, unknown>).message).toContain("snapshot infra down");
  });

  it("terminates the sandbox when a failure hits after creation but before the step loop", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle);
    // The image getter throws on its second serialization: the first is the
    // run manifest (before sandbox creation), the second is the initial
    // sandbox.json record (after creation) — simulating a write failure in
    // the window where an unhandled throw would leak the sandbox.
    let imageReads = 0;
    const startState = {
      kind: "base_environment" as const,
      get image(): string {
        imageReads += 1;
        if (imageReads === 2) throw new Error("sandbox record write failed");
        return "python:3.11";
      },
    };

    const result = await runSnapshotTask({
      manager,
      startState,
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("sandbox record write failed");
    expect(result.stepsCompleted).toBe(0);
    expect(terminated()).toBe(true);
  });

  it("records the cleanup attempt before terminating so sandbox.json never reads as in-progress", async () => {
    let recordDuringTerminate: Record<string, unknown> | undefined;
    const handle = {
      sandboxId: "sb-test-1",
      filesystem: {} as SandboxHandle["filesystem"],
      exec: async () => ({
        stdout: { readText: async () => "" },
        stderr: { readText: async () => "" },
        wait: async () => 0,
      }),
      terminate: async () => {
        recordDuringTerminate = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
      },
    } as unknown as SandboxHandle;

    await runSnapshotTask({
      manager: fakeManager(handle),
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });

    expect(recordDuringTerminate?.keptOpen).toBe(false);
    expect(recordDuringTerminate?.terminated).toBe(false);
    expect(String(recordDuringTerminate?.note)).toContain("Terminating sandbox at end-of-run");
    const finalRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(finalRecord.terminated).toBe(true);
  });

  it("records a failed termination honestly instead of claiming cleanup", async () => {
    const { handle } = fakeSandbox([{}], "sb-test-1", { terminateBehavior: "throws" });
    const manager = fakeManager(handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });

    expect(result.status).toBe("completed");
    expect(result.keptOpen).toBe(false);
    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.terminated).toBe(false);
    expect((sandboxRecord.terminationError as Record<string, unknown>).message).toContain("terminate rejected");
    expect(String(sandboxRecord.note)).toContain("may still be running");
  });

  it("bounds a hanging termination with the cleanup timeout", async () => {
    const { handle } = fakeSandbox([{}], "sb-test-1", { terminateBehavior: "hangs" });
    const manager = fakeManager(handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
      cleanupTimeoutMs: 50,
    });

    expect(result.status).toBe("completed");
    const sandboxRecord = await readJson(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE));
    expect(sandboxRecord.terminated).toBe(false);
    expect((sandboxRecord.terminationError as Record<string, unknown>).message).toContain("timed out");
  });

  it("returns a failed result with a failed summary when sandbox creation fails", async () => {
    const result = await runSnapshotTask({
      manager: failingCreationManager(),
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toBe("no capacity");
    expect(result.sandboxId).toBeUndefined();
    expect(result.keptOpen).toBe(false);
    expect(result.stepsCompleted).toBe(0);

    const summary = await readJson(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE));
    expect(summary.status).toBe("failed");
    expect((summary.error as Record<string, unknown>).message).toBe("no capacity");
  });

  it("removes a stale sandbox record when a rerun fails before sandbox creation", async () => {
    const first = fakeSandbox([{}]);
    await runSnapshotTask({
      manager: fakeManager(first.handle),
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });
    expect(existsSync(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE))).toBe(true);

    const rerun = await runSnapshotTask({
      manager: failingCreationManager(),
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
    });
    expect(rerun.status).toBe("failed");
    expect(existsSync(join(outDir, SNAPSHOT_RUN_SANDBOX_FILE))).toBe(false);
  });

  it("rejects invalid timeout options synchronously, before any side effects", async () => {
    const manager = fakeManager(fakeSandbox([{}]).handle);
    await expect(
      runSnapshotTask({
        manager,
        startState: { kind: "base_environment" },
        steps: [{ name: "noop", command: "true" }],
        workdir: "/repo",
        outDir,
        stepTimeoutMs: 0,
      }),
    ).rejects.toThrow(/step-timeout-ms/);
    expect(manager.baseImageCreations).toBe(0);
    expect(await readdir(outDir)).toEqual([]);
  });

  it("does not fail the run when only the snapshot_created telemetry event is lost", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle);
    // now() call order: ... 5 = snapshot record, 6 = snapshot_created event.
    // Failing the sixth loses only the timeline event; the durable record in
    // snapshots.jsonl already landed.
    let nowCalls = 0;
    const nowIso = () => {
      nowCalls += 1;
      if (nowCalls === 6) throw new Error("timeline log hiccup");
      return new Date().toISOString();
    };

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
      nowIso,
    });

    expect(result.status).toBe("completed");
    expect(result.snapshotCount).toBe(1);
    expect(result.lastSnapshotId).toBe("snap-1");
    expect(terminated()).toBe(true);
    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.map((record) => record.event)).toEqual(["step_started", "step_completed"]);
    const snapshots = await readJsonl(join(outDir, SNAPSHOT_RUN_SNAPSHOTS_FILE));
    expect(snapshots.map((record) => record.snapshotId)).toEqual(["snap-1"]);
  });

  it("resolves with a failed result when the out dir cannot be prepared", async () => {
    const filePath = join(outDir, "not-a-dir");
    await writeFile(filePath, "occupied", "utf8");
    const manager = fakeManager(fakeSandbox([{}]).handle);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir: filePath,
    });

    expect(result.status).toBe("failed");
    expect(result.error).toBeDefined();
    expect(manager.baseImageCreations).toBe(0);
  });

  it("resolves with a failed result when writing the summary fails", async () => {
    const { handle, terminated } = fakeSandbox([{}]);
    const manager = fakeManager(handle);
    // now() call order for a clean one-step run: 1 = startedAt, 2 =
    // step_started, 3 = step.json, 4 = step_completed, 5 = snapshot record,
    // 6 = snapshot_created, 7 = summary finishedAt.
    let nowCalls = 0;
    const nowIso = () => {
      nowCalls += 1;
      if (nowCalls === 7) throw new Error("summary clock broke");
      return new Date().toISOString();
    };

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "noop", command: "true" }],
      workdir: "/repo",
      outDir,
      nowIso,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("summary clock broke");
    expect(result.stepsCompleted).toBe(1);
    expect(terminated()).toBe(true);
    expect(existsSync(join(outDir, SNAPSHOT_RUN_SUMMARY_FILE))).toBe(false);
  });

  it("bounds a hanging step exec with the step timeout", async () => {
    const hangingSandbox = {
      sandboxId: "sb-hang",
      filesystem: {} as SandboxHandle["filesystem"],
      exec: async () => await new Promise(() => undefined),
      terminate: async () => undefined,
    } as unknown as SandboxHandle;
    const manager = fakeManager(hangingSandbox);

    const result = await runSnapshotTask({
      manager,
      startState: { kind: "base_environment" },
      steps: [{ name: "stuck", command: "sleep infinity" }],
      workdir: "/repo",
      outDir,
      stepTimeoutMs: 50,
    });

    expect(result.status).toBe("failed");
    expect(result.error?.message).toContain("timed out");
    const stepEvents = await readJsonl(join(outDir, SNAPSHOT_RUN_STEPS_FILE));
    expect(stepEvents.map((record) => record.event)).toEqual(["step_started", "step_failed"]);
  });
});

describe("stepDirName", () => {
  it("builds ordered, slugged directory names", () => {
    expect(stepDirName(0, "Install deps!")).toBe("step-001-install-deps");
    expect(stepDirName(11, "???")).toBe("step-012");
  });
});

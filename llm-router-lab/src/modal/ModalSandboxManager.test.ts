import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ModalSandboxManager,
  isRetryableModalSnapshotFailure,
  type ExecResult,
} from "./ModalSandboxManager.js";
import { MANDATORY_UPLOAD_EXCLUDES } from "../sandbox/defaults.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";
import { buildUploadTarArgs, uploadArchiveEnvironment } from "../sandbox/uploadArchive.js";
import type { BaseSnapshotProgressEvent } from "../sandbox/runtime.js";
import { TimeoutError } from "../utils/concurrency.js";
import { runCommand } from "../utils/process.js";

describe("ModalSandboxManager retry helpers", () => {
  it("classifies transient snapshot failures for retry", () => {
    const timeout = new Error("Timeout expired");
    timeout.name = "TimeoutError";

    expect(isRetryableModalSnapshotFailure(timeout)).toBe(true);
    expect(isRetryableModalSnapshotFailure(new Error("permission denied"))).toBe(false);
  });
});

describe("ModalSandboxManager upload archive", () => {
  it("always excludes macOS AppleDouble and Finder metadata files from uploaded archives", async () => {
    const workingDir = await mkdtemp(join(tmpdir(), "llm-router-modal-upload-test-"));
    await mkdir(join(workingDir, "nested"), { recursive: true });
    await mkdir(join(workingDir, "node_modules", "pkg"), { recursive: true });
    await writeFile(join(workingDir, "keep.py"), "print('ok')\n", "utf8");
    await writeFile(join(workingDir, "._root.py"), "appledouble root\n", "utf8");
    await writeFile(join(workingDir, ".DS_Store"), "finder root\n", "utf8");
    await writeFile(join(workingDir, "nested", "keep.py"), "VALUE = 1\n", "utf8");
    await writeFile(join(workingDir, "nested", "._payload.py"), "appledouble nested\n", "utf8");
    await writeFile(join(workingDir, "nested", ".DS_Store"), "finder nested\n", "utf8");
    await writeFile(join(workingDir, "node_modules", "pkg", "index.js"), "module.exports = 1\n", "utf8");

    const sandbox = new FakeSandbox();
    const manager = new TestModalSandboxManager(async () => ({ stdout: "", stderr: "", exitCode: 0 }), async () => "im-upload-test", sandbox);

    await manager.createBaseSnapshot({
      workingDir,
      uploadExcludes: ["node_modules"],
    });
    await rm(workingDir, { recursive: true, force: true });

    expect(sandbox.archiveEntries).toEqual(expect.arrayContaining(["./", "./keep.py", "./nested/", "./nested/keep.py"]));
    expect(sandbox.archiveEntries.some((entry) => entry.includes("._"))).toBe(false);
    expect(sandbox.archiveEntries.some((entry) => entry.endsWith(".DS_Store"))).toBe(false);
    expect(sandbox.archiveEntries.some((entry) => entry.includes("node_modules"))).toBe(false);
  });

  it("makes platform metadata excludes mandatory and disables macOS copyfile sidecars", () => {
    expect(resolveUploadExcludes(["custom", "._*", "custom"])).toEqual(["custom", ...MANDATORY_UPLOAD_EXCLUDES]);
    expect(buildUploadTarArgs("/tmp/repo.tgz", "/repo", resolveUploadExcludes(["custom"]))).toEqual([
      "-czf",
      "/tmp/repo.tgz",
      "--exclude=custom",
      "--exclude=.DS_Store",
      "--exclude=*/.DS_Store",
      "--exclude=._*",
      "--exclude=*/._*",
      "-C",
      "/repo",
      ".",
    ]);
    expect(uploadArchiveEnvironment({ PATH: "/bin", COPYFILE_DISABLE: "0" })).toMatchObject({
      PATH: "/bin",
      COPYFILE_DISABLE: "1",
    });
  });
});

describe("ModalSandboxManager base snapshot progress", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("emits heartbeat, stale warning, and redacted setup output snippets", async () => {
    vi.useFakeTimers();
    const workingDir = await mkdtemp(join(tmpdir(), "llm-router-modal-manager-test-"));
    await writeFile(join(workingDir, "package.json"), "{}\n", "utf8");

    const events: BaseSnapshotProgressEvent[] = [];
    let execStarted = false;
    let resolveExec: ((result: ExecResult) => void) | undefined;
    const manager = new TestModalSandboxManager(
      async () => {
        execStarted = true;
        return await new Promise<ExecResult>((resolve) => {
          resolveExec = resolve;
        });
      },
      async () => "im-progress-test",
    );

    const snapshotPromise = manager.createBaseSnapshot({
      workingDir,
      setupCommands: ["API_KEY=abc123456789 ./setup.sh"],
      progress: {
        taskId: "task-1",
        artifactPath: "/tmp/base_snapshot_progress.jsonl",
        heartbeatIntervalMs: 1_000,
        staleWarningMs: 2_000,
        onProgress: (event) => {
          events.push(event);
        },
      },
    });

    await vi.waitFor(() => expect(execStarted).toBe(true));
    await vi.advanceTimersByTimeAsync(3_500);
    resolveExec?.({ stdout: "OPENAI_API_KEY=sk-secret-value-123 installed", stderr: "", exitCode: 0 });

    await expect(snapshotPromise).resolves.toBe("im-progress-test");
    await rm(workingDir, { recursive: true, force: true });

    expect(events.map((event) => event.eventType)).toEqual(
      expect.arrayContaining(["phase_started", "heartbeat", "stale_warning", "setup_output", "completed"]),
    );
    expect(events.find((event) => event.eventType === "heartbeat")).toMatchObject({
      phase: "running_setup_command",
      commandIndex: 0,
      commandCount: 1,
    });
    expect(events.find((event) => event.eventType === "stale_warning")).toMatchObject({
      phase: "running_setup_command",
      staleWarningMs: 2_000,
    });
    expect(events.find((event) => event.eventType === "setup_output")).toMatchObject({
      exitCode: 0,
      stdoutSnippet: expect.stringContaining("<redacted>"),
    });
    expect(events.some((event) => event.phase === "writing_state")).toBe(false);

    const serialized = JSON.stringify(events);
    expect(serialized).not.toContain("abc123456789");
    expect(serialized).not.toContain("sk-secret-value-123");
  });

  it("emits stale warnings when heartbeats are disabled", async () => {
    vi.useFakeTimers();
    const workingDir = await mkdtemp(join(tmpdir(), "llm-router-modal-manager-test-"));
    await writeFile(join(workingDir, "package.json"), "{}\n", "utf8");

    const events: BaseSnapshotProgressEvent[] = [];
    let execStarted = false;
    let resolveExec: ((result: ExecResult) => void) | undefined;
    const manager = new TestModalSandboxManager(
      async () => {
        execStarted = true;
        return await new Promise<ExecResult>((resolve) => {
          resolveExec = resolve;
        });
      },
      async () => "im-progress-test",
    );

    const snapshotPromise = manager.createBaseSnapshot({
      workingDir,
      setupCommands: ["./setup.sh"],
      progress: {
        heartbeatIntervalMs: 0,
        staleWarningMs: 1_000,
        onProgress: (event) => {
          events.push(event);
        },
      },
    });

    await vi.waitFor(() => expect(execStarted).toBe(true));
    await vi.advanceTimersByTimeAsync(1_500);
    resolveExec?.({ stdout: "ok", stderr: "", exitCode: 0 });

    await expect(snapshotPromise).resolves.toBe("im-progress-test");
    await rm(workingDir, { recursive: true, force: true });

    expect(events.some((event) => event.eventType === "heartbeat")).toBe(false);
    expect(events.find((event) => event.eventType === "stale_warning")).toMatchObject({
      phase: "running_setup_command",
      staleWarningMs: 1_000,
    });
  });
});

describe("ModalSandboxManager operation timeouts", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("caps exec with the shorter operation timeout when the command timeout is longer", async () => {
    vi.useFakeTimers();
    const manager = new ModalSandboxManager({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" }, { operationTimeoutMs: 5 });
    const sandbox = {
      exec: vi.fn(async () => ({
        stdout: { readText: async () => await new Promise<string>(() => undefined) },
        stderr: { readText: async () => "" },
        wait: async () => 0,
      })),
    };

    const execPromise = manager.exec(sandbox as any, "sleep forever", { timeoutMs: 86_400_000 });
    const rejection = expect(execPromise).rejects.toMatchObject({
      name: "TimeoutError",
      timeoutMs: 5,
    });
    await vi.advanceTimersByTimeAsync(5);

    await rejection;
    expect(sandbox.exec).toHaveBeenCalledWith(["bash", "-lc", "sleep forever"], expect.objectContaining({ timeoutMs: 86_400_000 }));
    await manager.close();
  });

  it("rethrows snapshot lookup operation timeouts instead of treating them as missing cache entries", async () => {
    vi.useFakeTimers();
    const manager = new ModalSandboxManager({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" }, { operationTimeoutMs: 5 });
    vi.spyOn(manager.client.images, "fromId").mockImplementation(async () => await new Promise(() => undefined));

    const lookupPromise = manager.snapshotExists("im-timeout");
    const rejection = expect(lookupPromise).rejects.toBeInstanceOf(TimeoutError);
    await vi.advanceTimersByTimeAsync(5);

    await rejection;
    await manager.close();
  });

  it("returns false for missing snapshots", async () => {
    const manager = new ModalSandboxManager({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" }, { operationTimeoutMs: 5 });
    vi.spyOn(manager.client.images, "fromId").mockRejectedValue(new Error("not found"));

    await expect(manager.snapshotExists("im-missing")).resolves.toBe(false);
    await manager.close();
  });

  it("retries transient sandbox creation failures", async () => {
    vi.useFakeTimers();
    const manager = new ModalSandboxManager({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" }, { operationTimeoutMs: 5_000 });
    const sandbox = { sandboxId: "sb-retry" };
    vi.spyOn(manager.client.apps, "fromName").mockResolvedValue({} as any);
    vi.spyOn(manager.client.images, "fromId").mockResolvedValue({} as any);
    const create = vi
      .spyOn(manager.client.sandboxes, "create")
      .mockRejectedValueOnce(new Error("Sandbox creation rate limit (5/s) exceeded"))
      .mockResolvedValueOnce(sandbox as any);

    const createPromise = manager.createSandboxFromSnapshot("im-retry");
    await vi.advanceTimersByTimeAsync(1_000);

    await expect(createPromise).resolves.toBe(sandbox);
    expect(create).toHaveBeenCalledTimes(2);
    await manager.close();
  });

  it("does not retry permanent sandbox creation failures", async () => {
    const manager = new ModalSandboxManager({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" }, { operationTimeoutMs: 5_000 });
    vi.spyOn(manager.client.apps, "fromName").mockResolvedValue({} as any);
    vi.spyOn(manager.client.images, "fromId").mockResolvedValue({} as any);
    const create = vi.spyOn(manager.client.sandboxes, "create").mockRejectedValue(new Error("permission denied"));

    await expect(manager.createSandboxFromSnapshot("im-denied")).rejects.toThrow("permission denied");
    expect(create).toHaveBeenCalledTimes(1);
    await manager.close();
  });

  it("does not retry snapshots after the local operation timeout fires", async () => {
    vi.useFakeTimers();
    const manager = new ModalSandboxManager({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" }, { operationTimeoutMs: 5 });
    const sandbox = {
      snapshotFilesystem: vi.fn(async () => await new Promise(() => undefined)),
    };

    const snapshotPromise = manager.snapshot(sandbox as any);
    const rejection = expect(snapshotPromise).rejects.toBeInstanceOf(TimeoutError);
    await vi.advanceTimersByTimeAsync(5);

    await rejection;
    expect(sandbox.snapshotFilesystem).toHaveBeenCalledTimes(1);
    await manager.close();
  });
});

class FakeSandbox {
  terminated = false;
  archiveEntries: string[] = [];
  filesystem = {
    makeDirectory: vi.fn(async () => undefined),
    copyFromLocal: vi.fn(async (localPath: string) => {
      const result = await runCommand("tar", ["-tzf", localPath]);
      this.archiveEntries = result.stdout.split(/\r?\n/).filter(Boolean);
    }),
    remove: vi.fn(async () => undefined),
  };

  async exec() {
    return {
      stdout: { readText: async () => "" },
      stderr: { readText: async () => "" },
      wait: async () => 0,
    };
  }

  async terminate() {
    this.terminated = true;
  }
}

class TestModalSandboxManager extends ModalSandboxManager {
  constructor(
    private readonly execImpl: () => Promise<ExecResult>,
    private readonly snapshotImpl: () => Promise<string>,
    private readonly sandbox: FakeSandbox = new FakeSandbox(),
  ) {
    super({ appName: "test", baseImage: "python:3.11", workdir: "/workspace/repo" });
  }

  override async createSandboxFromBaseImage(): Promise<any> {
    return this.sandbox;
  }

  override async exec(): Promise<ExecResult> {
    return await this.execImpl();
  }

  override async snapshot(): Promise<string> {
    return await this.snapshotImpl();
  }
}

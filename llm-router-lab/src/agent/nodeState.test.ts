import { afterEach, describe, expect, it, vi } from "vitest";
import type { SandboxHandle } from "../sandbox/runtime.js";
import { NODE_STATE_PATH, readState } from "./nodeState.js";
import type { SandboxNodeState } from "./types.js";

const STATE: SandboxNodeState = {
  schemaVersion: 1,
  kind: "sandbox_node_state",
  task: { environment: "test", taskId: "task-1" },
  depth: 3,
  messages: [],
  createdAt: "2026-01-01T00:00:00.000Z",
  instructions: "fix it",
};

describe("node state reads", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("reads state through the sandbox filesystem by default", async () => {
    const exec = vi.fn();
    const sandbox = fakeSandbox({
      readText: vi.fn(async () => JSON.stringify(STATE)),
      exec,
    });

    await expect(readState(sandbox)).resolves.toMatchObject({ depth: 3 });
    expect(sandbox.filesystem.readText).toHaveBeenCalledWith(NODE_STATE_PATH);
    expect(exec).not.toHaveBeenCalled();
  });

  it("falls back to an in-sandbox cat when the filesystem read hangs", async () => {
    vi.useFakeTimers();
    const exec = vi.fn(async () => ({
      stdout: { readText: async () => JSON.stringify(STATE) },
      stderr: { readText: async () => "" },
      wait: async () => 0,
    }));
    const sandbox = fakeSandbox({
      readText: vi.fn(async () => await new Promise<string>(() => undefined)),
      exec,
    });

    const result = readState(sandbox, { filesystemReadTimeoutMs: 5, fallbackCommandTimeoutMs: 25 });
    await vi.advanceTimersByTimeAsync(5);

    await expect(result).resolves.toMatchObject({ depth: 3 });
    expect(exec).toHaveBeenCalledWith(
      ["bash", "-lc", 'cat -- "$ROUTER_LAB_NODE_STATE_PATH"'],
      expect.objectContaining({
        mode: "text",
        timeoutMs: 25,
        env: { ROUTER_LAB_NODE_STATE_PATH: NODE_STATE_PATH },
      }),
    );
  });

  it("uses one total timeout budget across filesystem read and fallback", async () => {
    vi.useFakeTimers();
    const exec = vi.fn(async () => ({
      stdout: { readText: async () => await new Promise<string>(() => undefined) },
      stderr: { readText: async () => "" },
      wait: async () => 0,
    }));
    const sandbox = fakeSandbox({
      readText: vi.fn(async () => await new Promise<string>(() => undefined)),
      exec,
    });

    const result = readState(sandbox, { totalTimeoutMs: 15, filesystemReadTimeoutMs: 5, fallbackCommandTimeoutMs: 25 });
    await vi.advanceTimersByTimeAsync(5);

    expect(exec).toHaveBeenCalledWith(
      ["bash", "-lc", 'cat -- "$ROUTER_LAB_NODE_STATE_PATH"'],
      expect.objectContaining({ timeoutMs: 10 }),
    );

    const expectedFailure = expect(result).rejects.toThrow(/fallback command timed out.*after 10ms/);
    await vi.advanceTimersByTimeAsync(10);
    await expectedFailure;
  });

  it("does not hide non-infrastructure filesystem read errors", async () => {
    const exec = vi.fn();
    const sandbox = fakeSandbox({
      readText: vi.fn(async () => {
        throw new Error(`missing ${NODE_STATE_PATH}`);
      }),
      exec,
    });

    await expect(readState(sandbox)).rejects.toThrow(`missing ${NODE_STATE_PATH}`);
    expect(exec).not.toHaveBeenCalled();
  });
});

function fakeSandbox(options: {
  readText: SandboxHandle["filesystem"]["readText"];
  exec: SandboxHandle["exec"];
}): SandboxHandle {
  return {
    filesystem: {
      stat: vi.fn(),
      listFiles: vi.fn(),
      readBytes: vi.fn(),
      readText: options.readText,
      writeText: vi.fn(),
      makeDirectory: vi.fn(),
    } as unknown as SandboxHandle["filesystem"],
    exec: options.exec,
    terminate: vi.fn(),
  };
}

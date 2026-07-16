import { afterEach, describe, expect, it, vi } from "vitest";
import type { SandboxHandle } from "../sandbox/runtime.js";
import {
  createNextNodeState,
  createRootNodeState,
  NODE_STATE_PATH,
  prepareNodeStateForContinuation,
  readState,
  userMessage,
  writeState,
} from "./nodeState.js";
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

  it("falls back after retryable filesystem infrastructure errors", async () => {
    const exec = vi.fn(async () => ({
      stdout: { readText: async () => JSON.stringify(STATE) },
      stderr: { readText: async () => "" },
      wait: async () => 0,
    }));
    const sandbox = fakeSandbox({
      readText: vi.fn(async () => {
        throw new Error("fetch failed");
      }),
      exec,
    });

    await expect(readState(sandbox)).resolves.toMatchObject({ depth: 3 });
    expect(exec).toHaveBeenCalledOnce();
  });

  it("reports fallback command failures with optional stderr", async () => {
    for (const stderr of ["", "cat failed"]) {
      const sandbox = fakeSandbox({
        readText: vi.fn(async () => {
          throw new Error("fetch failed");
        }),
        exec: vi.fn(async () => ({
          stdout: { readText: async () => "" },
          stderr: { readText: async () => stderr },
          wait: async () => 7,
        })),
      });
      await expect(readState(sandbox)).rejects.toThrow(
        stderr.length === 0 ? "exited with code 7" : "exited with code 7: cat failed",
      );
    }
  });

  it("validates and exhausts the total read budget", async () => {
    const sandbox = fakeSandbox({
      readText: vi.fn(async () => await new Promise<string>(() => undefined)),
      exec: vi.fn(),
    });
    await expect(readState(sandbox, { totalTimeoutMs: Number.POSITIVE_INFINITY })).rejects.toThrow(
      "totalTimeoutMs must be finite",
    );

    vi.useFakeTimers();
    const result = readState(sandbox, { totalTimeoutMs: 1, filesystemReadTimeoutMs: 5 });
    const rejection = expect(result).rejects.toThrow(/read budget exhausted.*after 1ms/);
    await vi.advanceTimersByTimeAsync(1);
    await rejection;
    expect(sandbox.exec).not.toHaveBeenCalled();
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

describe("node state writes", () => {
  it("creates root and continuation states and persists formatted JSON", async () => {
    const root = createRootNodeState({
      task: { environment: "test", taskId: "task-1" },
      message: "Fix it",
      instructions: "Use tools",
    });
    expect(root).toMatchObject({
      depth: 0,
      messages: [expect.objectContaining({ role: "user" })],
      instructions: "Use tools",
    });
    expect(userMessage("Hello")).toMatchObject({
      role: "user",
      content: [{ type: "text", text: "Hello" }],
    });

    const next = createNextNodeState({ previous: root, messages: [], depth: 1 });
    expect(next).toMatchObject({ task: root.task, depth: 1, messages: [], instructions: "Use tools" });

    const makeDirectory = vi.fn(async () => undefined);
    const writeText = vi.fn(async () => undefined);
    const sandbox = fakeSandbox({ readText: vi.fn(), exec: vi.fn() });
    sandbox.filesystem.makeDirectory = makeDirectory;
    sandbox.filesystem.writeText = writeText;
    await writeState(sandbox, next);
    expect(makeDirectory).toHaveBeenCalledWith("/router-lab", { createParents: true });
    expect(writeText).toHaveBeenCalledWith(`${JSON.stringify(next, null, 2)}\n`, NODE_STATE_PATH);
  });

  it("removes failed assistant messages before continuing a trajectory", () => {
    const failedState = {
      ...STATE,
      messages: [
        userMessage("Fix it"),
        {
          role: "assistant" as const,
          content: [],
          stopReason: "error" as const,
          timestamp: Date.now(),
        } as unknown as SandboxNodeState["messages"][number],
      ],
    };

    expect(prepareNodeStateForContinuation(failedState).messages).toEqual([
      expect.objectContaining({ role: "user" }),
    ]);
    expect(prepareNodeStateForContinuation(STATE)).toBe(STATE);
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

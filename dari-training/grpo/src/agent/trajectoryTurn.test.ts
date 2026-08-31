import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { ModelRef } from "../types.js";
import type { SandboxHandle } from "../sandbox/runtime.js";
import type { SandboxNodeState, SandboxRunOptions } from "./types.js";

const mocks = vi.hoisted(() => ({
  resolveModel: vi.fn((ref: ModelRef) => {
    if (ref.provider === "placeholder") {
      throw new Error("placeholder model should not be resolved");
    }
    return {
      id: ref.model,
      provider: ref.provider,
      reasoning: false,
      thinkingLevelMap: { off: "none" },
    };
  }),
  runPiCoreSandboxTurn: vi.fn(),
}));

vi.mock("../models/modelRegistry.js", () => ({
  resolveModel: mocks.resolveModel,
}));

vi.mock("./piAgentRunner.js", () => ({
  runPiCoreSandboxTurn: mocks.runPiCoreSandboxTurn,
}));

import { NODE_STATE_PATH } from "./nodeState.js";
import { runTrajectoryTurn } from "./trajectoryTurn.js";

describe("runTrajectoryTurn", () => {
  const tempRoots: string[] = [];

  afterEach(async () => {
    vi.clearAllMocks();
    await Promise.all(tempRoots.splice(0).map((path) => rm(path, { recursive: true, force: true })));
  });

  it("retries a transient sandbox operation abort instead of ending the trajectory", async () => {
    const artifactsRoot = await mkdtemp(join(tmpdir(), "trajectory-turn-"));
    tempRoots.push(artifactsRoot);
    const state = nodeState();
    const sandbox = fakeSandbox(state);
    const manager = {
      createSandboxFromSnapshot: vi.fn()
        .mockRejectedValueOnce(new Error("This operation was aborted"))
        .mockResolvedValueOnce(sandbox),
      snapshot: vi.fn(async () => "snap-next"),
    };
    mocks.runPiCoreSandboxTurn.mockImplementation(async (options: any) => {
      const assistant = assistantMessage();
      const messages = [...options.messages, assistant];
      return {
        messages,
        events: [{ type: "turn_end", message: assistant, toolResults: [] }],
        assistantMessage: assistant,
        terminal: true,
        stopReason: "stop",
        toolCallCount: 0,
        toolErrorCount: 0,
        hadModelError: false,
        hadToolError: false,
        trace: {
          schemaVersion: 1,
          kind: "pi_agent_core_turn_trace",
          model: options.modelRef,
          thinkingLevel: "off",
          startedAt: "2026-01-01T00:00:00.000Z",
          durationMs: 1,
          input: {
            systemPrompt: options.systemPrompt,
            messages: options.messages,
            availableTools: [],
          },
          messagesAfterTurn: messages,
          assistantMessage: assistant,
          terminal: true,
          toolCallCount: 0,
          toolErrorCount: 0,
          hadModelError: false,
          hadToolError: false,
          toolCalls: [],
          eventCount: 1,
        },
      };
    });

    const result = await runTrajectoryTurn({
      manager,
      run: runOptions(artifactsRoot),
      runId: "run-1",
      trajectoryId: "traj-1",
      policy: "grpo",
      current: { snapshotId: "snap-start", depth: 0 },
      artifactsRoot,
      modelForTurn: async () => ({ provider: "openai", model: "gpt-test", thinkingLevel: "off" }),
    });

    expect(result.status).toBe("completed");
    expect(manager.createSandboxFromSnapshot).toHaveBeenCalledTimes(2);
    expect(mocks.runPiCoreSandboxTurn).toHaveBeenCalledOnce();
  });

  it("does not resolve routed-stream placeholder models before shared routing runs", async () => {
    const artifactsRoot = await mkdtemp(join(tmpdir(), "trajectory-turn-"));
    tempRoots.push(artifactsRoot);
    const servedModel: ModelRef = {
      provider: "anthropic",
      model: "claude-sonnet-4-6",
      thinkingLevel: "medium",
    };
    const state = nodeState();
    const sandbox = fakeSandbox(state);
    const manager = {
      createSandboxFromSnapshot: vi.fn(async () => sandbox),
      snapshot: vi.fn(async () => "snap-next"),
    };
    mocks.runPiCoreSandboxTurn.mockImplementation(async (options: any) => {
      expect(options.modelRef).toEqual({
        provider: "openai",
        model: "gpt-5.6-sol",
        thinkingLevel: "off",
      });
      expect(options.model).toMatchObject({
        provider: "openai",
        id: "gpt-5.6-sol",
      });
      const assistant = assistantMessage();
      const messages = [...options.messages, assistant];
      return {
        messages,
        events: [{ type: "turn_end", message: assistant, toolResults: [] }],
        assistantMessage: assistant,
        terminal: true,
        stopReason: "stop",
        toolCallCount: 0,
        toolErrorCount: 0,
        hadModelError: false,
        hadToolError: false,
        trace: {
          schemaVersion: 1,
          kind: "pi_agent_core_turn_trace",
          model: options.resolvedModelRef?.() ?? options.modelRef,
          thinkingLevel: servedModel.thinkingLevel,
          startedAt: "2026-01-01T00:00:00.000Z",
          durationMs: 1,
          input: {
            systemPrompt: options.systemPrompt,
            messages: options.messages,
            availableTools: [],
          },
          messagesAfterTurn: messages,
          assistantMessage: assistant,
          terminal: true,
          toolCallCount: 0,
          toolErrorCount: 0,
          hadModelError: false,
          hadToolError: false,
          toolCalls: [],
          eventCount: 1,
        },
      };
    });

    const result = await runTrajectoryTurn({
      manager,
      run: runOptions(artifactsRoot),
      runId: "run-1",
      trajectoryId: "traj-1",
      policy: "grpo",
      current: { snapshotId: "snap-start", depth: 0 },
      artifactsRoot,
      modelForTurn: async () => ({
        modelRef: {
          provider: "placeholder",
          model: "highest-cost-candidate",
          thinkingLevel: "max",
        },
        streamFn: (() => {
          throw new Error("stream not used by this mock");
        }) as any,
        resolvedModelRef: () => servedModel,
      }),
    });

    expect(result.status).toBe("completed");
    expect(result.step?.turn.model).toEqual(servedModel);
    expect(mocks.resolveModel).toHaveBeenCalledOnce();
    expect(mocks.resolveModel).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-5.6-sol",
      thinkingLevel: "off",
    });
    expect(mocks.runPiCoreSandboxTurn).toHaveBeenCalledOnce();
    expect(sandbox.filesystem.writeText).toHaveBeenCalledWith(
      expect.stringContaining('"depth": 1'),
      NODE_STATE_PATH,
    );
  });
});

function nodeState(): SandboxNodeState {
  return {
    schemaVersion: 1,
    kind: "sandbox_node_state",
    task: { environment: "test", taskId: "task-1" },
    depth: 0,
    messages: [{ role: "user", content: [{ type: "text", text: "Fix it" }], timestamp: 1 } as AgentMessage],
    createdAt: "2026-01-01T00:00:00.000Z",
    instructions: "Use tools",
  };
}

function runOptions(outDir: string): SandboxRunOptions {
  return {
    task: { environment: "test", taskId: "task-1" },
    message: "Fix it",
    workingDir: "/repo",
    outDir,
    sandbox: { workdir: "/repo" },
    testCommand: "true",
    maxTurns: 1,
  };
}

function fakeSandbox(state: SandboxNodeState): SandboxHandle {
  return {
    filesystem: {
      stat: vi.fn(),
      listFiles: vi.fn(),
      readBytes: vi.fn(),
      readText: vi.fn(async (path: string) => {
        expect(path).toBe(NODE_STATE_PATH);
        return JSON.stringify(state);
      }),
      writeText: vi.fn(),
      makeDirectory: vi.fn(),
    },
    exec: vi.fn(),
    terminate: vi.fn(),
  };
}

function assistantMessage(): AgentMessage {
  return {
    role: "assistant",
    content: [{ type: "text", text: "done" }],
    stopReason: "stop",
    timestamp: 2,
  } as AgentMessage;
}

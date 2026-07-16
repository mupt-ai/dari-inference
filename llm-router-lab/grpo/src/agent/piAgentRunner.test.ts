import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getModelApiKey: vi.fn(),
  runAgentLoopContinue: vi.fn(),
  streamSimple: vi.fn(() => ({ stream: true })),
}));

vi.mock("@earendil-works/pi-agent-core", () => ({
  runAgentLoopContinue: mocks.runAgentLoopContinue,
}));

vi.mock("../models/modelRegistry.js", () => ({
  FIREWORKS_PROVIDER: "fireworks",
  getModelApiKey: mocks.getModelApiKey,
}));

vi.mock("@earendil-works/pi-ai", () => ({
  clampThinkingLevel: (model: { reasoning?: boolean }, level: string) => (model.reasoning ? level : "off"),
  streamSimple: mocks.streamSimple,
}));

import { DEFAULT_AGENT_INSTRUCTIONS } from "./defaults.js";
import { runPiCoreSandboxTurn } from "./piAgentRunner.js";

function fakeSandbox() {
  return {
    filesystem: {
      stat: vi.fn(),
      listFiles: vi.fn(),
      readText: vi.fn(),
      writeText: vi.fn(),
      makeDirectory: vi.fn(),
    },
    exec: vi.fn(),
  };
}

const assistantMessage = (content: any[] = [{ type: "text", text: "done" }], stopReason = "stop") => ({
  role: "assistant",
  content,
  stopReason,
  timestamp: Date.now(),
});

const modelRef = { provider: "test-provider", model: "test-model" };

describe("runPiCoreSandboxTurn", () => {
  beforeEach(() => {
    mocks.getModelApiKey.mockReset();
    mocks.runAgentLoopContinue.mockReset();
    mocks.streamSimple.mockClear();
  });

  it("runs exactly one turn and reports terminal assistant output", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (context, config, emit) => {
      expect(config.convertToLlm(context.messages)).toEqual(context.messages);
      await expect(config.getSteeringMessages()).resolves.toEqual([]);
      await expect(config.getFollowUpMessages()).resolves.toEqual([]);
      expect(config.shouldStopAfterTurn()).toBe(true);
      expect(config.toolExecution).toBe("sequential");
      expect(context.systemPrompt).toBe("sys");
      expect(context.tools.map((tool: any) => tool.name)).toEqual(["read", "write", "edit", "bash"]);
      const assistant = assistantMessage();
      context.messages.push(assistant);
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    const result = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: "sys",
      messages: [{ role: "user", content: [{ type: "text", text: "hi" }], timestamp: 1 } as any],
      model: { id: "model" } as any,
      modelRef,
    });

    expect(result.terminal).toBe(true);
    expect(result.stopReason).toBe("stop");
    expect(result.assistantMessage).toMatchObject({ role: "assistant", stopReason: "stop" });
    expect(result.toolCallCount).toBe(0);
    expect(result.toolErrorCount).toBe(0);
    expect(result.hadModelError).toBe(false);
    expect(result.hadToolError).toBe(false);
    expect(result.messages).toHaveLength(2);
    expect(result.trace).toMatchObject({
      kind: "pi_agent_core_turn_trace",
      model: modelRef,
      input: {
        systemPrompt: "sys",
        messages: [{ role: "user", content: [{ type: "text", text: "hi" }], timestamp: 1 }],
        availableTools: [
          { name: "read" },
          { name: "write" },
          { name: "edit" },
          { name: "bash" },
        ],
      },
      terminal: true,
      toolCallCount: 0,
      toolErrorCount: 0,
      eventCount: 1,
    });
  });

  it("passes provider-specific API key resolution into the agent loop", async () => {
    mocks.getModelApiKey.mockReturnValue("fw-test");
    mocks.runAgentLoopContinue.mockImplementation(async (_context, config, emit) => {
      expect(config.getApiKey("fireworks")).toBe("fw-test");
      expect(mocks.getModelApiKey).toHaveBeenCalledWith("fireworks");
      const assistant = assistantMessage();
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: { id: "model", provider: "fireworks" } as any,
      modelRef: { provider: "fireworks", model: "model" },
    });
  });

  it("attaches a deterministic Fireworks prompt-cache session id", async () => {
    const sessionIds: Array<string | undefined> = [];
    mocks.runAgentLoopContinue.mockImplementation(async (_context, config, emit) => {
      sessionIds.push(config.sessionId);
      const assistant = assistantMessage();
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    const baseOptions = {
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: { id: "accounts/fireworks/models/deepseek-v4-pro", provider: "fireworks" } as any,
      modelRef: { provider: "fireworks", model: "deepseek-v4-pro" },
      promptCacheScope: {
        runId: "run-1",
        task: { environment: "swebench_verified", taskId: "task-1" },
        trajectoryId: "rollout-001",
      },
    };

    await runPiCoreSandboxTurn(baseOptions);
    await runPiCoreSandboxTurn(baseOptions);
    await runPiCoreSandboxTurn({
      ...baseOptions,
      model: { id: "accounts/fireworks/models/qwen3p7-plus", provider: "fireworks" } as any,
      modelRef: { provider: "fireworks", model: "qwen3p7-plus" },
    });
    await runPiCoreSandboxTurn({
      ...baseOptions,
      promptCacheScope: { ...baseOptions.promptCacheScope, trajectoryId: "branch-turn-002--p--cheap" },
    });

    expect(sessionIds[0]).toMatch(/^llm-router-lab-fw-[0-9a-f]{40}$/);
    expect(sessionIds[1]).toBe(sessionIds[0]);
    expect(sessionIds[2]).not.toBe(sessionIds[0]);
    expect(sessionIds[3]).not.toBe(sessionIds[0]);
  });

  it("leaves non-Fireworks model options unchanged", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (_context, config, emit) => {
      expect(config.sessionId).toBeUndefined();
      const assistant = assistantMessage();
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: { id: "gpt-5", provider: "openai" } as any,
      modelRef: { provider: "openai", model: "gpt-5" },
      promptCacheScope: {
        runId: "run-1",
        task: { environment: "swebench_verified", taskId: "task-1" },
        trajectoryId: "rollout-001",
      },
    });
  });

  it("uses per-model thinking levels and defaults reasoning models to xhigh", async () => {
    const requested: Array<string | undefined> = [];
    mocks.runAgentLoopContinue.mockImplementation(async (_context, config, emit) => {
      requested.push(config.reasoning);
      const assistant = assistantMessage();
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    const defaultsToXhigh = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: { id: "accounts/fireworks/models/deepseek-v4-pro", reasoning: true } as any,
      modelRef: { provider: "fireworks", model: "deepseek-v4-pro" },
    });
    const explicitHigh = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: { id: "accounts/fireworks/models/deepseek-v4-pro", reasoning: true } as any,
      modelRef: { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "high" },
    });
    const explicitOff = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: { id: "accounts/fireworks/models/deepseek-v4-pro", reasoning: true } as any,
      modelRef: { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "off" },
    });

    expect(requested).toEqual(["xhigh", "high", undefined]);
    expect(defaultsToXhigh.trace.thinkingLevel).toBe("xhigh");
    expect(explicitHigh.trace.thinkingLevel).toBe("high");
    expect(explicitOff.trace.thinkingLevel).toBe("off");
  });

  it("keeps max as the logical key for provider-level thinking mapping", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (_context, config, emit) => {
      expect(config.reasoning).toBe("max");
      expect((config.model.thinkingLevelMap as Record<string, string>)["max"]).toBe(
        "provider-ultra",
      );
      const assistant = assistantMessage();
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    const result = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: DEFAULT_AGENT_INSTRUCTIONS,
      messages: [],
      model: {
        id: "reasoning-model",
        provider: "test-provider",
        reasoning: true,
        thinkingLevelMap: { max: "provider-ultra" },
      } as any,
      modelRef: { ...modelRef, thinkingLevel: "max" },
    });

    expect(result.trace.thinkingLevel).toBe("max");
  });

  it("reports tool calls, tool errors, and model errors", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (context, _config, emit) => {
      const assistant = assistantMessage([{ type: "toolCall", id: "call-1", name: "bash", args: {} }], "error");
      context.messages.push(assistant);
      emit({ type: "tool_execution_end", toolCallId: "call-1", toolName: "bash", result: {}, isError: true });
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    const result = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: "sys",
      messages: [],
      model: { id: "model" } as any,
      modelRef,
      toolTimeoutMs: 10,
    });

    expect(result.terminal).toBe(false);
    expect(result.toolCallCount).toBe(1);
    expect(result.toolErrorCount).toBe(1);
    expect(result.hadModelError).toBe(true);
    expect(result.hadToolError).toBe(true);
    expect(result.trace.toolCalls).toEqual([
      {
        toolCallId: "call-1",
        toolName: "bash",
        args: {},
        result: {},
        isError: true,
      },
    ]);
  });

  it("wraps model streams with an abort timeout and preserves provider options when requested", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (_context, config, emit, _unused, streamFn) => {
      expect(streamFn).toBeTypeOf("function");
      expect(config.sessionId).toMatch(/^llm-router-lab-fw-[0-9a-f]{40}$/);
      const parent = new AbortController();
      expect(streamFn({ id: "m" }, [{ role: "user", content: [] }], { ...config, signal: parent.signal })).toEqual({ stream: true });
      expect(mocks.streamSimple).toHaveBeenCalledOnce();
      const streamOptions = (mocks.streamSimple.mock.calls[0] as any[] | undefined)?.[2];
      expect(streamOptions).toMatchObject({ sessionId: config.sessionId });
      expect(streamOptions?.signal).toBeInstanceOf(AbortSignal);
      const assistant = assistantMessage([], "aborted");
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    const result = await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: "sys",
      messages: [],
      model: { id: "accounts/fireworks/models/deepseek-v4-pro", provider: "fireworks" } as any,
      modelRef: { provider: "fireworks", model: "deepseek-v4-pro" },
      modelTimeoutMs: 100,
      promptCacheScope: {
        runId: "run-1",
        task: { environment: "swebench_verified", taskId: "task-1" },
        trajectoryId: "rollout-001",
      },
    });

    expect(result.hadModelError).toBe(true);
    expect(result.stopReason).toBe("aborted");
  });

  it("passes the turn timeout as an agent-loop abort signal", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (_context, _config, emit, signal) => {
      expect(signal).toBeInstanceOf(AbortSignal);
      expect(signal?.aborted).toBe(false);
      const assistant = assistantMessage();
      emit({ type: "turn_end", message: assistant, toolResults: [] });
    });

    await runPiCoreSandboxTurn({
      sandbox: fakeSandbox() as any,
      workdir: "/repo",
      systemPrompt: "sys",
      messages: [],
      model: { id: "model" } as any,
      modelRef,
      turnTimeoutMs: 100,
    });
  });

  it("throws when the agent loop does not emit an assistant turn_end", async () => {
    mocks.runAgentLoopContinue.mockImplementation(async (_context, _config, emit) => {
      emit({ type: "turn_end", message: { role: "user", content: [], timestamp: 1 }, toolResults: [] });
    });

    await expect(
      runPiCoreSandboxTurn({
        sandbox: fakeSandbox() as any,
        workdir: "/repo",
        systemPrompt: "sys",
        messages: [],
        model: { id: "model" } as any,
        modelRef,
      }),
    ).rejects.toThrow("Pi agent-core loop ended without an assistant turn_end event");
  });
});

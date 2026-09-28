import { createHash } from "node:crypto";
import { clampThinkingLevel, streamSimple, type Message, type Model } from "@earendil-works/pi-ai";
import { runAgentLoopContinue, type AgentContext, type AgentTool, type AgentEvent, type AgentLoopConfig, type AgentMessage, type StreamFn } from "@earendil-works/pi-agent-core";
import { FIREWORKS_PROVIDER, getModelApiKey } from "../models/modelRegistry.js";
import type { ModelRef, TaskRef } from "../types.js";
import { elapsedMs, nowIso } from "../utils/time.js";
import { DEFAULT_SANDBOX_THINKING_LEVEL } from "./defaults.js";
import type { SandboxHandle } from "../sandbox/runtime.js";
import type { SandboxThinkingLevel } from "./thinking.js";
import { createSandboxTools, getSandboxToolSpecs, type SandboxToolSpec } from "../sandbox/tools.js";
import { connectMcp, type McpServer } from "../sandbox/mcpTools.js";
import type { PiAgentToolTrace, PiAgentTurnTrace, SandboxOneTurnResult, SandboxRoutingInput, SandboxTokenUsage } from "./types.js";

export interface RunPiCoreSandboxTurnOptions {
  sandbox: SandboxHandle;
  workdir: string;
  agentUser?: string | undefined;
  mcpServers?: readonly McpServer[] | undefined;
  systemPrompt: string;
  messages: AgentMessage[];
  model: Model<any>;
  modelRef: ModelRef;
  modelTimeoutMs?: number | undefined;
  toolTimeoutMs?: number | undefined;
  operationTimeoutMs?: number | undefined;
  thinkingLevel?: SandboxThinkingLevel | undefined;
  turnTimeoutMs?: number | undefined;
  promptCacheScope?: PromptCacheScope | undefined;
  streamFn?: StreamFn | undefined;
  resolvedModelRef?: (() => ModelRef | undefined) | undefined;
}

export interface PromptCacheScope {
  runId: string;
  task: Pick<TaskRef, "environment" | "taskId">;
  trajectoryId: string;
}

export async function runPiCoreSandboxTurn(options: RunPiCoreSandboxTurnOptions): Promise<SandboxOneTurnResult> {
  const started = process.hrtime.bigint();
  const startedAt = nowIso();
  const mcp = options.mcpServers === undefined || options.mcpServers.length === 0
    ? undefined
    : await connectMcp(options.sandbox, options.mcpServers);
  try {
    return await runTurn(options, started, startedAt, mcp?.tools ?? [], mcp?.specs ?? []);
  } finally {
    await mcp?.close();
  }
}

async function runTurn(
  options: RunPiCoreSandboxTurnOptions,
  started: bigint,
  startedAt: string,
  mcpTools: AgentTool<any>[],
  mcpSpecs: SandboxToolSpec[],
): Promise<SandboxOneTurnResult> {
  const input: SandboxRoutingInput = {
    systemPrompt: options.systemPrompt,
    messages: structuredClone(options.messages) as AgentMessage[],
    availableTools: [...getSandboxToolSpecs(), ...mcpSpecs],
  };
  const messages = structuredClone(options.messages) as AgentMessage[];
  const events: AgentEvent[] = [];
  const requestedThinkingLevel = options.thinkingLevel ?? options.modelRef.thinkingLevel ?? DEFAULT_SANDBOX_THINKING_LEVEL;
  const thinkingLevel = effectiveThinkingLevelForModel(options.model, requestedThinkingLevel);
  const reasoning = thinkingLevel === "off" ? undefined : thinkingLevel;
  const fireworksSessionId = fireworksPromptCacheSessionId(options, thinkingLevel);
  const context: AgentContext = {
    systemPrompt: input.systemPrompt,
    messages,
    tools: [
      ...createSandboxTools({
        sandbox: options.sandbox,
        workdir: options.workdir,
        defaultTimeoutMs: options.toolTimeoutMs,
        operationTimeoutMs: options.operationTimeoutMs,
        user: options.agentUser,
      }),
      ...mcpTools,
    ],
  };
  const streamFn = modelStreamFn(options.modelTimeoutMs, options.streamFn);
  const config: AgentLoopConfig = {
    model: options.model,
    convertToLlm: (agentMessages) => agentMessages as Message[],
    shouldStopAfterTurn: () => true,
    getSteeringMessages: async () => [],
    getFollowUpMessages: async () => [],
    toolExecution: "sequential",
    getApiKey: getModelApiKey,
    ...(reasoning === undefined ? {} : { reasoning: reasoning as NonNullable<AgentLoopConfig["reasoning"]> }),
    ...(fireworksSessionId === undefined ? {} : { sessionId: fireworksSessionId }),
  };

  await runAgentLoopContinue(
    context,
    config,
    async (event) => {
      events.push(structuredClone(event) as AgentEvent);
    },
    timeoutSignal(options.turnTimeoutMs),
    streamFn,
  );

  const lastTurn = [...events].reverse().find((event): event is Extract<AgentEvent, { type: "turn_end" }> => event.type === "turn_end");
  const assistant = lastTurn?.message.role === "assistant" ? lastTurn.message : undefined;
  if (!assistant) throw new Error("Pi agent-core loop ended without an assistant turn_end event");

  const stopReason = assistant.stopReason;
  const toolCallCount = assistant.content.filter((content) => content.type === "toolCall").length;
  const toolErrorCount = events.filter((event) => event.type === "tool_execution_end" && event.isError).length;
  const usage = usageFromAssistant(assistant);
  const hadModelError = stopReason === "error" || stopReason === "aborted";
  const hadToolError = toolErrorCount > 0;
  const terminal = !hadModelError && toolCallCount === 0;
  const durationMs = elapsedMs(started);
  const resolvedModelRef = options.resolvedModelRef?.() ?? options.modelRef;
  const trace: PiAgentTurnTrace = {
    schemaVersion: 1,
    kind: "pi_agent_core_turn_trace",
    model: resolvedModelRef,
    thinkingLevel: resolvedModelRef.thinkingLevel ?? thinkingLevel,
    startedAt,
    durationMs,
    input,
    messagesAfterTurn: structuredClone(context.messages) as AgentMessage[],
    assistantMessage: structuredClone(assistant) as AgentMessage,
    ...(usage === undefined ? {} : { usage }),
    ...(stopReason === undefined ? {} : { stopReason }),
    terminal,
    toolCallCount,
    toolErrorCount,
    hadModelError,
    hadToolError,
    toolCalls: buildToolTrace(events, assistant),
    eventCount: events.length,
  };

  return {
    messages: context.messages,
    events,
    assistantMessage: structuredClone(assistant) as AgentMessage,
    terminal,
    ...(stopReason === undefined ? {} : { stopReason }),
    toolCallCount,
    toolErrorCount,
    ...(usage === undefined ? {} : { usage }),
    hadModelError,
    hadToolError,
    trace,
  };
}

function effectiveThinkingLevelForModel(model: Model<any>, thinkingLevel: SandboxThinkingLevel): SandboxThinkingLevel {
  if (thinkingLevel === "max") {
    const providerValue = (model.thinkingLevelMap as Record<string, string | null | undefined> | undefined)?.["max"];
    if (providerValue === undefined || providerValue === null) {
      throw new Error(`Model ${model.provider}/${model.id} does not support max thinking`);
    }
    // Keep the logical map key here. pi-ai's provider adapters resolve
    // model.thinkingLevelMap[reasoning] while constructing the provider
    // payload; returning providerValue would cause standard-looking values to
    // be mapped a second time.
    return "max";
  }
  return clampThinkingLevel(model, thinkingLevel) as SandboxThinkingLevel;
}

function timeoutSignal(timeoutMs: number | undefined): AbortSignal | undefined {
  if (timeoutMs === undefined || timeoutMs <= 0) return undefined;
  return AbortSignal.timeout(timeoutMs);
}

function modelStreamFn(
  timeoutMs: number | undefined,
  streamFn: StreamFn | undefined,
): StreamFn | undefined {
  if (timeoutMs === undefined) return streamFn;
  const baseStreamFn = streamFn ?? streamSimple;
  return (model, context, options = {}) => {
    const timeoutSignal = AbortSignal.timeout(timeoutMs);
    const signals = [options.signal, timeoutSignal].filter((signal): signal is AbortSignal => signal !== undefined);
    return baseStreamFn(model, context, { ...options, signal: AbortSignal.any(signals) });
  };
}

function fireworksPromptCacheSessionId(options: RunPiCoreSandboxTurnOptions, thinkingLevel: SandboxThinkingLevel): string | undefined {
  if (options.modelRef.provider !== FIREWORKS_PROVIDER) return undefined;
  const scope = options.promptCacheScope;
  if (scope === undefined) {
    // The core turn runner does not otherwise know the task/run boundary. Avoid
    // sharing a Fireworks cache namespace for unrelated direct callers.
    return undefined;
  }
  const digest = createHash("sha256")
    .update(
      JSON.stringify({
        kind: "dari-training.fireworks.prompt-cache.v1",
        runId: scope.runId,
        task: { environment: scope.task.environment, taskId: scope.task.taskId },
        trajectoryId: scope.trajectoryId,
        model: { provider: options.modelRef.provider, id: options.model.id, thinkingLevel },
      }),
    )
    .digest("hex")
    .slice(0, 40);
  return `dari-training-fw-${digest}`;
}

function buildToolTrace(events: AgentEvent[], assistant: Extract<AgentMessage, { role: "assistant" }>): PiAgentToolTrace[] {
  const traces = new Map<string, PiAgentToolTrace>();
  for (const content of assistant.content) {
    if (content.type !== "toolCall") continue;
    traces.set(content.id, {
      toolCallId: content.id,
      toolName: content.name,
      args: toolCallArguments(content),
    });
  }

  for (const event of events) {
    if (event.type === "tool_execution_start") {
      traces.set(event.toolCallId, {
        ...(traces.get(event.toolCallId) ?? { toolCallId: event.toolCallId, toolName: event.toolName }),
        toolCallId: event.toolCallId,
        toolName: event.toolName,
        args: event.args,
      });
    }
    if (event.type === "tool_execution_end") {
      traces.set(event.toolCallId, {
        ...(traces.get(event.toolCallId) ?? { toolCallId: event.toolCallId, toolName: event.toolName }),
        toolCallId: event.toolCallId,
        toolName: event.toolName,
        result: event.result,
        isError: event.isError,
      });
    }
  }

  return [...traces.values()];
}

function toolCallArguments(content: { arguments?: unknown; args?: unknown }): unknown {
  return content.arguments ?? content.args;
}

function usageFromAssistant(message: Extract<AgentMessage, { role: "assistant" }>): SandboxTokenUsage | undefined {
  const usage = message.usage;
  if (!usage) return undefined;
  return {
    input: usage.input,
    output: usage.output,
    cacheRead: usage.cacheRead,
    cacheWrite: usage.cacheWrite,
    ...(usage.cacheWrite1h === undefined ? {} : { cacheWrite1h: usage.cacheWrite1h }),
    totalTokens: usage.totalTokens,
    cost: {
      input: usage.cost.input,
      output: usage.cost.output,
      cacheRead: usage.cost.cacheRead,
      cacheWrite: usage.cost.cacheWrite,
      total: usage.cost.total,
    },
  };
}

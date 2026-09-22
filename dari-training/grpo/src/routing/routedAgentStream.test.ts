import { describe, expect, it, vi } from "vitest";

import type { AssistantMessage, Context, Tool } from "@earendil-works/pi-ai/base";

import type { JsonObject } from "../types.js";
import type {
  ProductionInteractionRequest,
  ProductionRoutedInteractionResult,
  ProductionRoutingExperiment,
} from "./productionRouting.js";
import {
  createRoutedAgentStream,
  modelRefFromRuntimeResult,
} from "./routedAgentStream.js";

const usage = {
  input: 10,
  output: 4,
  cacheRead: 2,
  cacheWrite: 1,
  totalTokens: 17,
  cost: {
    input: 0.01,
    output: 0.02,
    cacheRead: 0.001,
    cacheWrite: 0.003,
    total: 0.034,
  },
};

describe("routed agent stream", () => {
  it("builds a production interaction and converts normalized output into an assistant message", async () => {
    let received: Parameters<ProductionRoutingExperiment["runRoutedInteraction"]>[0] | undefined;
    const result = runtimeResult({
      stopReason: "tool_use",
      items: [
        {
          type: "message",
          content: [
            { type: "text", text: "Use the tool." },
            { type: "ignored", text: "nope" },
          ],
        },
        {
          type: "reasoning",
          summary: ["Checked state"],
          content: ["Need repo read"],
        },
        {
          type: "tool_call",
          id: "unused",
          callId: "call_read",
          namespace: "sandbox",
          name: "read",
          input: JSON.stringify({ path: "/repo/file.ts" }),
        },
      ],
    });
    const onResult = vi.fn();
    const onRoutedModelRef = vi.fn();
    const stream = createRoutedAgentStream({
      experiment: experiment(async (args) => {
        received = args;
        const selectorRun = await args.selectorBackend.select({
          messages: [],
          candidates: [{ model: "openai/gpt-4.1-mini", reasoningEffort: "off" }],
          evals: args.evals,
          selectorModel: "selector",
          selectorInput: { candidate_pairs: [] },
          selectorRequest: { model: "selector", messages: [] },
          startedAt: Date.now(),
          modelFallbackEnabled: false,
        });
        expect(selectorRun.decision.selectedModel).toBe("openai/gpt-4.1-mini");
        return result;
      }),
      evals: [{ id: "eval" }],
      prefixHits: [{ hash: "a".repeat(64), conversation_id: "conversation-1" }],
      selectorAdapter: async (args) => ({
        decision: {
          selectedModel: args.candidates[0]!.model,
          reasoningEffort: args.candidates[0]!.reasoningEffort,
          reason: "test",
        },
        selectorModel: args.selectorModel,
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        selectorRequest: args.selectorRequest,
        outputText: "{}",
        usage: null,
        latencyMs: 1,
      }),
      previousDecision: {
        model: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
        reason: "prior",
      },
      onRoutedModelRef,
      onResult,
    })(
      {} as never,
      {
        systemPrompt: "system",
        messages: [
          { role: "user", content: "hello" },
          {
            role: "user",
            content: [
              { type: "text", text: "see image" },
              { type: "image", mimeType: "image/png", data: "abc" },
              { type: "unknown", text: "skip" },
            ],
          },
          {
            role: "assistant",
            content: [
              { type: "text", text: "I'll inspect." },
              { type: "toolCall", id: "call_read", name: "read", arguments: { path: "/repo/file.ts" } },
            ],
          },
          {
            role: "toolResult",
            toolCallId: "call_read",
            toolName: "read",
            content: [{ type: "text", text: "contents" }],
            isError: false,
          },
        ],
        tools: [tool()],
      } as Context,
      {
        temperature: 0,
        maxTokens: 100,
        sessionId: "session-1",
        metadata: { trace: "abc" },
      },
    );

    const message = await stream.result();

    expect(received).toMatchObject({
      evals: [{ id: "eval" }],
      prefixHits: [{ hash: "a".repeat(64), conversation_id: "conversation-1" }],
      previousDecision: {
        model: "openai/gpt-4.1-mini",
        reasoningEffort: "off",
        reason: "prior",
      },
      interaction: {
        sourceProtocol: "openai_chat",
        model: "dari/routing",
        parallelToolCalls: false,
        stream: false,
        generation: { temperature: 0, maxOutputTokens: 100 },
        promptCacheKey: "session-1",
        metadata: { trace: "abc" },
      },
    });
    expect(received?.interaction.items).toEqual([
      {
        type: "message",
        role: "system",
        content: [{ type: "text", text: "system" }],
        contentShape: "string",
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "text", text: "hello" }],
        contentShape: "string",
      },
      {
        type: "message",
        role: "user",
        content: [
          { type: "text", text: "see image" },
          { type: "image", url: "data:image/png;base64,abc" },
        ],
        contentShape: "parts",
      },
      {
        type: "message",
        role: "assistant",
        content: [{ type: "text", text: "I'll inspect." }],
        contentShape: "string",
      },
      {
        type: "tool_call",
        callId: "call_read",
        kind: "function",
        name: "read",
        input: JSON.stringify({ path: "/repo/file.ts" }),
      },
      {
        type: "tool_result",
        callId: "call_read",
        kind: "function",
        name: "read",
        output: [{ type: "text", text: "contents" }],
        outputShape: "parts",
        isError: false,
      },
    ]);
    expect(received?.interaction.tools).toEqual([{
      kind: "function",
      name: "read",
      description: "Read a file",
      parameters: { type: "object" },
    }]);
    expect(message).toMatchObject({
      role: "assistant",
      content: [
        { type: "text", text: "Use the tool." },
        { type: "thinking", thinking: "Checked state\nNeed repo read" },
        {
          type: "toolCall",
          id: "call_read",
          name: "sandbox__read",
          arguments: { path: "/repo/file.ts" },
        },
      ],
      api: "openai-responses",
      provider: "openai",
      model: "gpt-4.1-mini",
      usage,
      stopReason: "toolUse",
    });
    expect(onRoutedModelRef).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-4.1-mini",
      thinkingLevel: "off",
    });
    expect(onResult).toHaveBeenCalledWith(result);
  });

  it("handles sparse context, fallback tool-call input, stop reasons, and runtime errors", async () => {
    const sparse = await runOnce(runtimeResult({
      errorMessage: "provider warning",
      stopReason: "length",
      items: [
        { type: "message", content: "ignored" },
        { type: "reasoning", summary: [], content: [] },
        { type: "tool_call", name: "search", input: "not-json" },
      ],
    }), {
      messages: [
        { role: "user", content: 123 },
        { role: "assistant", content: [] },
      ],
    } as unknown as Context);

    expect(sparse.interaction.items).toEqual([
      {
        type: "message",
        role: "user",
        content: [{ type: "text", text: "123" }],
        contentShape: "parts",
      },
      {
        type: "message",
        role: "assistant",
        content: [],
        contentShape: "null",
      },
    ]);
    expect(sparse.message).toMatchObject({
      content: [{ type: "toolCall", id: "call_2", name: "search", arguments: { input: "not-json" } }],
      stopReason: "length",
      errorMessage: "provider warning",
    });

    await expectStopReason("tool_use", "toolUse");
    await expectStopReason("error", "error");
    await expectStopReason("aborted", "aborted");
    await expectStopReason("anything-else", "stop");

    const errorStream = createRoutedAgentStream({
      experiment: experiment(async () => {
        throw new Error("runtime failed");
      }),
      evals: [],
      selectorAdapter: async () => {
        throw new Error("should not run");
      },
    })({} as never, { messages: [] } as Context, undefined);
    expect(await errorStream.result()).toMatchObject({
      stopReason: "error",
      errorMessage: "runtime failed",
      usage: {
        input: 0,
        output: 0,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens: 0,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
      },
    });
  });

  it("uses an explicit routed interaction instead of deriving one from placeholder stream options", async () => {
    const explicitInteraction: ProductionInteractionRequest = {
      sourceProtocol: "openai_chat",
      model: "dari/routing",
      items: [{
        type: "message",
        role: "user",
        content: [{ type: "text", text: "full trajectory" }],
        contentShape: "string",
      }],
      tools: [],
      parallelToolCalls: false,
      generation: {},
      stream: false,
    };
    let received: JsonObject | undefined;
    const stream = createRoutedAgentStream({
      experiment: experiment(async (args) => {
        received = args.interaction;
        return runtimeResult({ stopReason: "stop", items: [] });
      }),
      evals: [],
      selectorAdapter: async () => {
        throw new Error("unused");
      },
      interaction: explicitInteraction,
    })(
      {} as never,
      { systemPrompt: "full", messages: [{ role: "user", content: "full history" }] } as Context,
      {
        temperature: 0,
        maxTokens: 100,
        sessionId: "placeholder-cache-key",
        metadata: { trace: "explicit" },
      },
    );

    await stream.result();

    expect(received).toEqual({
      ...explicitInteraction,
      generation: { temperature: 0, maxOutputTokens: 100 },
      metadata: { trace: "explicit" },
    });
    expect(JSON.stringify(received)).not.toContain("placeholder-cache-key");
    expect(JSON.stringify(received)).not.toContain("full history");
  });

  it("returns an error assistant message for malformed normalized output", async () => {
    const badSource = runtimeResult({ stopReason: "stop", items: [] });
    badSource.output["source"] = [];
    expect(await runMalformedOutput(badSource)).toMatchObject({
      stopReason: "error",
      errorMessage: "Expected routed runtime JSON object",
    });

    const badTimestamp = runtimeResult({ stopReason: "stop", items: [] });
    badTimestamp.output["createdAtMs"] = "now";
    expect(await runMalformedOutput(badTimestamp)).toMatchObject({
      stopReason: "error",
      errorMessage: "Expected routed runtime numeric field createdAtMs",
    });

    const onResult = vi.fn();
    const onRoutedModelRef = vi.fn();
    const badItems = runtimeResult({ stopReason: "stop", items: [] });
    badItems.output["items"] = {};
    const stream = createRoutedAgentStream({
      experiment: experiment(async () => badItems),
      evals: [],
      selectorAdapter: async () => {
        throw new Error("unused");
      },
      onRoutedModelRef,
      onResult,
    })({} as never, { messages: [] } as Context, undefined);
    expect(await stream.result()).toMatchObject({
      stopReason: "error",
      errorMessage: "Routed runtime output items must be an array",
    });
    expect(onRoutedModelRef).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-4.1-mini",
      thinkingLevel: "off",
    });
    expect(onResult).not.toHaveBeenCalled();
  });

  it("keeps settled routed usage on runtime errors after provider execution", async () => {
    const settled = runtimeResult({ stopReason: "stop", items: [] });
    settled.output["usage"] = {
      ...usage,
      cost: { ...usage.cost, total: 0.123 },
    };
    const error = Object.assign(new Error("policy unavailable"), {
      runtimeResult: settled,
    });
    const onResult = vi.fn();
    const onRoutedModelRef = vi.fn();
    const stream = createRoutedAgentStream({
      experiment: experiment(async () => {
        throw error;
      }),
      evals: [],
      selectorAdapter: async () => {
        throw new Error("unused");
      },
      onRoutedModelRef,
      onResult,
    })({} as never, { messages: [] } as Context, undefined);

    expect(await stream.result()).toMatchObject({
      provider: "openai",
      model: "gpt-4.1-mini",
      usage: { cost: { total: 0.123 } },
      stopReason: "error",
      errorMessage: "policy unavailable",
    });
    expect(onRoutedModelRef).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-4.1-mini",
      thinkingLevel: "off",
    });
    expect(onResult).not.toHaveBeenCalled();
  });

  it("keeps routed usage when the post-runtime result callback fails", async () => {
    const result = runtimeResult({ stopReason: "stop", items: [] });
    result.output["usage"] = {
      ...usage,
      cost: { ...usage.cost, total: 0.456 },
    };
    const onResult = vi.fn(async () => {
      throw new Error("artifact write failed");
    });
    const onRoutedModelRef = vi.fn();
    const stream = createRoutedAgentStream({
      experiment: experiment(async () => result),
      evals: [],
      selectorAdapter: async () => {
        throw new Error("unused");
      },
      onRoutedModelRef,
      onResult,
    })({} as never, { messages: [] } as Context, undefined);

    expect(await stream.result()).toMatchObject({
      provider: "openai",
      model: "gpt-4.1-mini",
      usage: { cost: { total: 0.456 } },
      stopReason: "error",
      errorMessage: "artifact write failed",
    });
    expect(onRoutedModelRef).toHaveBeenCalledTimes(1);
    expect(onRoutedModelRef).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-4.1-mini",
      thinkingLevel: "off",
    });
    expect(onResult).toHaveBeenCalledWith(result);
  });

  it("parses the routed runtime model ref with reasoning effort", () => {
    expect(modelRefFromRuntimeResult(runtimeResult({ stopReason: "stop", items: [] }))).toEqual({
      provider: "openai",
      model: "gpt-4.1-mini",
      thinkingLevel: "off",
    });
  });
});

async function expectStopReason(
  runtimeStopReason: string,
  expected: AssistantMessage["stopReason"],
): Promise<void> {
  const { message } = await runOnce(runtimeResult({ stopReason: runtimeStopReason, items: [] }));
  expect(message.stopReason).toBe(expected);
}

async function runOnce(
  result: ProductionRoutedInteractionResult,
  context: Context = { messages: [] } as Context,
): Promise<{
  interaction: JsonObject;
  message: AssistantMessage;
}> {
  let interaction: JsonObject | undefined;
  const stream = createRoutedAgentStream({
    experiment: experiment(async (args) => {
      interaction = args.interaction;
      return result;
    }),
    evals: [],
    selectorAdapter: async () => {
      throw new Error("selector should not be called by this fake");
    },
  })({} as never, context, undefined);
  const message = await stream.result();
  if (interaction === undefined) throw new Error("expected routed interaction");
  return { interaction, message };
}

async function runMalformedOutput(
  result: ProductionRoutedInteractionResult,
): Promise<AssistantMessage> {
  return (await runOnce(result)).message;
}

function experiment(
  runRoutedInteraction: ProductionRoutingExperiment["runRoutedInteraction"],
): ProductionRoutingExperiment {
  return {
    publicEvalCatalog: [],
    sourceRoutingStrategy: "dari",
    speculativeRouting: false,
    buildRoutingState: async () => ({
      routing: {},
      selectorInput: {},
    }),
    runRoutedInteraction,
  };
}

function runtimeResult(args: {
  responseId?: string;
  errorMessage?: string;
  stopReason: string;
  items: JsonObject[];
}): ProductionRoutedInteractionResult {
  return {
    routing: {
      selectedModel: "openai/gpt-4.1-mini",
      reasoningEffort: "off",
      reason: "test",
    },
    output: {
      ...(args.responseId === undefined ? {} : { responseId: args.responseId }),
      ...(args.errorMessage === undefined ? {} : { errorMessage: args.errorMessage }),
      createdAtMs: 1_700_000_000_000,
      source: { provider: "openai", api: "openai-responses", model: "gpt-4.1-mini" },
      items: args.items,
      usage,
      stopReason: args.stopReason,
    },
  };
}

function tool(): Tool {
  return {
    name: "read",
    description: "Read a file",
    parameters: { type: "object" },
  } as Tool;
}

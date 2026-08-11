import {
  createAssistantMessageEventStream,
  type AssistantMessage,
  type AssistantMessageEventStream,
  type Context,
  type Message,
  type Model,
  type SimpleStreamOptions,
  type StopReason,
  type Tool,
  type ToolCall,
  type Usage,
} from "@earendil-works/pi-ai/base";

import { parseModelSpec } from "../models/modelRegistry.js";
import type { JsonObject, JsonValue, ModelRef } from "../types.js";
import type {
  ProductionRoutedInteractionResult,
  ProductionRoutingExperiment,
  ProductionRoutingPreviousDecision,
  ProductionSelectorAdapter,
} from "./productionRouting.js";

const GRPO_POLICY_CONTEXT_WINDOW_CHARS = 65_536 * 4;

export interface RoutedAgentStreamOptions {
  experiment: ProductionRoutingExperiment;
  evals: JsonObject[];
  selectorAdapter: ProductionSelectorAdapter;
  request?: JsonObject;
  prefixHits?: JsonObject[];
  previousDecision?: ProductionRoutingPreviousDecision;
  onRoutedModelRef?: (modelRef: ModelRef) => void;
  onResult?: (result: ProductionRoutedInteractionResult) => void | Promise<void>;
}

export function createRoutedAgentStream(
  options: RoutedAgentStreamOptions,
): (model: Model<any>, context: Context, streamOptions?: SimpleStreamOptions) => AssistantMessageEventStream {
  return (_model, context, streamOptions) => {
    const stream = createAssistantMessageEventStream();
    queueMicrotask(async () => {
      let completedResult: ProductionRoutedInteractionResult | undefined;
      let reportedRoutedModelRef = false;
      try {
        const result = await options.experiment.runRoutedChatCompletion({
          request: routedRequest(options.request, context, streamOptions),
          evals: options.evals,
          selectorBackend: {
            selectorModel: "grpo-policy",
            contextWindowChars: async () => GRPO_POLICY_CONTEXT_WINDOW_CHARS,
            select: options.selectorAdapter,
          },
          ...(options.prefixHits === undefined ? {} : { prefixHits: options.prefixHits }),
          ...(options.previousDecision === undefined
            ? {}
            : { previousDecision: options.previousDecision }),
        });
        completedResult = result;
        options.onRoutedModelRef?.(modelRefFromRuntimeResult(result));
        reportedRoutedModelRef = true;
        const message = assistantMessageFromRuntime(result);
        await options.onResult?.(result);
        stream.end(message);
      } catch (error) {
        const settledResult = runtimeResultFromError(error) ?? completedResult;
        if (settledResult !== undefined && !reportedRoutedModelRef) {
          options.onRoutedModelRef?.(modelRefFromRuntimeResult(settledResult));
        }
        stream.end(runtimeErrorMessage(error, settledResult));
      }
    });
    return stream;
  };
}

function routedRequest(
  request: JsonObject | undefined,
  context: Context,
  streamOptions: SimpleStreamOptions | undefined,
): JsonObject {
  if (request === undefined) return chatCompletionRequest(context, streamOptions);
  return {
    ...request,
    ...(streamOptions?.temperature === undefined ? {} : { temperature: streamOptions.temperature }),
    ...(streamOptions?.maxTokens === undefined ? {} : { max_completion_tokens: streamOptions.maxTokens }),
    ...(streamOptions?.metadata === undefined ? {} : { metadata: jsonObject(streamOptions.metadata) }),
  };
}

export function modelRefFromRuntimeResult(
  result: Pick<ProductionRoutedInteractionResult, "routing">,
): ModelRef {
  return parseModelSpec(`${result.routing.selectedModel}:${result.routing.reasoningEffort}`);
}

function chatCompletionRequest(
  context: Context,
  options: SimpleStreamOptions | undefined,
): JsonObject {
  return {
    model: "dari/routing",
    messages: [
      ...(context.systemPrompt ? [{ role: "system", content: context.systemPrompt }] : []),
      ...context.messages.map(chatMessage),
    ],
    tools: (context.tools ?? []).map(chatTool),
    parallel_tool_calls: false,
    stream: false,
    ...(options?.temperature === undefined ? {} : { temperature: options.temperature }),
    ...(options?.maxTokens === undefined ? {} : { max_completion_tokens: options.maxTokens }),
    ...(options?.sessionId === undefined ? {} : { prompt_cache_key: options.sessionId }),
    ...(options?.metadata === undefined ? {} : { metadata: jsonObject(options.metadata) }),
  };
}

function chatMessage(message: Message): JsonObject {
  if (message.role === "user") {
    return {
      role: "user",
      content: chatContent(message.content),
    };
  }
  if (message.role === "assistant") {
    const text = message.content
      .filter((block) => block.type === "text")
      .map((block) => block.text)
      .join("");
    const toolCalls = message.content.flatMap((block) => {
      if (block.type !== "toolCall") return [];
      return [
        {
          id: block.id,
          type: "function",
          function: {
            name: block.name,
            arguments: JSON.stringify(block.arguments ?? {}),
          },
        },
      ];
    });
    return {
      role: "assistant",
      content: text.length === 0 ? null : text,
      ...(toolCalls.length === 0 ? {} : { tool_calls: toolCalls }),
    };
  }
  return {
    role: "tool",
    tool_call_id: message.toolCallId,
    content: chatContent(message.content),
  };
}

function chatContent(content: unknown): JsonValue {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return String(content ?? "");
  const parts: JsonValue[] = [];
  for (const block of content) {
    if (typeof block !== "object" || block === null || Array.isArray(block)) continue;
    const record = block as Record<string, unknown>;
    if (record["type"] === "text" && typeof record["text"] === "string") {
      parts.push({ type: "text", text: record["text"] });
      continue;
    }
    if (
      record["type"] !== "image" ||
      typeof record["mimeType"] !== "string" ||
      typeof record["data"] !== "string"
    ) {
      continue;
    }
    parts.push({
      type: "image_url",
      image_url: { url: `data:${record["mimeType"]};base64,${record["data"]}` },
    });
  }
  return parts;
}

function chatTool(tool: Tool): JsonObject {
  return {
    type: "function",
    function: {
      name: tool.name,
      description: tool.description,
      parameters: jsonObject(tool.parameters),
    },
  };
}

function assistantMessageFromRuntime(
  result: ProductionRoutedInteractionResult,
): AssistantMessage {
  const output = result.output;
  const source = jsonObject(output["source"]);
  const responseId = optionalString(output["responseId"]);
  const errorMessage = optionalString(output["errorMessage"]);
  return {
    role: "assistant",
    content: outputContent(output),
    api: stringField(source, "api"),
    provider: stringField(source, "provider"),
    model: stringField(source, "model"),
    usage: usage(output["usage"]),
    stopReason: stopReason(output["stopReason"]),
    timestamp: numberField(output, "createdAtMs"),
    ...(responseId === undefined ? {} : { responseId }),
    ...(errorMessage === undefined ? {} : { errorMessage }),
  };
}

function outputContent(output: JsonObject): AssistantMessage["content"] {
  const items = output["items"];
  if (!Array.isArray(items)) throw new Error("Routed runtime output items must be an array");
  const content: AssistantMessage["content"] = [];
  items.forEach((item, index) => {
    const record = jsonObject(item);
    if (record["type"] === "message") {
      const parts = record["content"];
      if (!Array.isArray(parts)) return;
      const text = parts
        .map((part) => jsonObject(part))
        .filter((part) => part["type"] === "text")
        .map((part) => stringField(part, "text"))
        .join("");
      if (text.length > 0) content.push({ type: "text", text });
      return;
    }
    if (record["type"] === "reasoning") {
      const summary = stringArray(record["summary"]);
      const reasoning = [...summary, ...stringArray(record["content"])].join("\n");
      if (reasoning.length > 0) content.push({ type: "thinking", thinking: reasoning });
      return;
    }
    if (record["type"] === "tool_call") {
      content.push(toolCall(record, index));
    }
  });
  return content;
}

function toolCall(item: JsonObject, index: number): ToolCall {
  const input = item["input"];
  return {
    type: "toolCall",
    id: optionalString(item["callId"]) ?? optionalString(item["id"]) ?? `call_${index}`,
    name: optionalString(item["namespace"])
      ? `${stringField(item, "namespace")}__${stringField(item, "name")}`
      : stringField(item, "name"),
    arguments: typeof input === "string" ? parseToolInput(input) : jsonObject(input ?? {}),
  };
}

function runtimeErrorMessage(
  error: unknown,
  result?: ProductionRoutedInteractionResult,
): AssistantMessage {
  const text = error instanceof Error ? error.message : String(error);
  if (result !== undefined) {
    try {
      const output = result.output;
      const source = jsonObject(output["source"]);
      return {
        role: "assistant",
        content: [],
        api: stringField(source, "api"),
        provider: stringField(source, "provider"),
        model: stringField(source, "model"),
        usage: usage(output["usage"]),
        stopReason: "error",
        errorMessage: text,
        timestamp: numberField(output, "createdAtMs"),
      };
    } catch {
      // Fall back to the generic routing-runtime error shape below.
    }
  }
  return {
    role: "assistant",
    content: [],
    api: "dari-routing-runtime",
    provider: "dari",
    model: "dari/routing",
    usage: zeroUsage(),
    stopReason: "error",
    errorMessage: text,
    timestamp: Date.now(),
  };
}

function runtimeResultFromError(error: unknown): ProductionRoutedInteractionResult | undefined {
  if (typeof error !== "object" || error === null || !("runtimeResult" in error)) return undefined;
  const result = (error as { runtimeResult?: unknown }).runtimeResult;
  if (typeof result !== "object" || result === null) return undefined;
  const routing = (result as { routing?: unknown }).routing;
  const output = (result as { output?: unknown }).output;
  if (typeof routing !== "object" || routing === null || typeof output !== "object" || output === null) {
    return undefined;
  }
  return result as ProductionRoutedInteractionResult;
}

function usage(value: unknown): Usage {
  const record = jsonObject(value);
  const cost = jsonObject(record["cost"]);
  return {
    input: numberField(record, "input"),
    output: numberField(record, "output"),
    cacheRead: numberField(record, "cacheRead"),
    cacheWrite: numberField(record, "cacheWrite"),
    totalTokens: numberField(record, "totalTokens"),
    cost: {
      input: numberField(cost, "input"),
      output: numberField(cost, "output"),
      cacheRead: numberField(cost, "cacheRead"),
      cacheWrite: numberField(cost, "cacheWrite"),
      total: numberField(cost, "total"),
    },
  };
}

function zeroUsage(): Usage {
  return {
    input: 0,
    output: 0,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
}

function stopReason(value: unknown): StopReason {
  if (value === "length") return "length";
  if (value === "tool_use") return "toolUse";
  if (value === "error") return "error";
  if (value === "aborted") return "aborted";
  return "stop";
}

function parseToolInput(value: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(value);
    return jsonObject(parsed);
  } catch {
    return { input: value };
  }
}

function jsonObject(value: unknown): JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("Expected routed runtime JSON object");
  }
  return value as JsonObject;
}

function stringField(value: JsonObject, key: string): string {
  const field = value[key];
  if (typeof field !== "string") throw new Error(`Expected routed runtime string field ${key}`);
  return field;
}

function optionalString(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function numberField(value: JsonObject, key: string): number {
  const field = value[key];
  if (typeof field !== "number" || !Number.isFinite(field)) {
    throw new Error(`Expected routed runtime numeric field ${key}`);
  }
  return field;
}

function stringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((entry): entry is string => typeof entry === "string");
}

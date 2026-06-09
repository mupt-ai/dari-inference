import type { RoutingDecision } from "./types";

export function chatCompletionResponse(args: {
  id: string;
  model: string;
  message: Record<string, unknown>;
  routing: RoutingDecision;
}): Record<string, unknown> {
  return {
    id: completionId(args.id),
    object: "chat.completion",
    created: createdSeconds(args.message),
    model: args.model,
    choices: [
      {
        index: 0,
        message: assistantMessagePayload(args.message),
        finish_reason: finishReason(args.message),
      },
    ],
    usage: usagePayload(args.message),
    dari_routing: routingPayload(args.routing),
  };
}

export function sseStream(args: {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
}): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const completion = completionId(args.id);
  const created = Math.floor(Date.now() / 1000);

  return new ReadableStream({
    async start(controller) {
      const send = (value: unknown) => controller.enqueue(encoder.encode(`data: ${JSON.stringify(value)}\n\n`));
      const done = () => controller.enqueue(encoder.encode("data: [DONE]\n\n"));

      send(chunk({ completion, created, model: args.model, delta: {}, finishReason: null, routing: args.routing }));
      send(chunk({ completion, created, model: args.model, delta: { role: "assistant" }, finishReason: null }));

      let finalMessage: Record<string, unknown> | null = null;
      const argumentDeltaSeen = new Set<string>();
      try {
        for await (const event of args.events) {
          const type = event.type;
          if (type === "text_delta" && typeof event.delta === "string" && event.delta) {
            send(chunk({ completion, created, model: args.model, delta: { content: event.delta }, finishReason: null }));
          } else if (type === "toolcall_start") {
            send(chunk({ completion, created, model: args.model, delta: { tool_calls: [toolCallStartDelta(event)] }, finishReason: null }));
          } else if (type === "toolcall_delta" && typeof event.delta === "string" && event.delta) {
            for (const key of toolCallStreamKeys(event)) argumentDeltaSeen.add(key);
            send(chunk({ completion, created, model: args.model, delta: { tool_calls: [toolCallArgumentsDelta(event)] }, finishReason: null }));
          } else if (type === "toolcall_end" && isRecord(event.toolCall)) {
            const argumentsAlreadyStreamed = toolCallStreamKeys(event).some((key) => argumentDeltaSeen.has(key));
            send(chunk({ completion, created, model: args.model, delta: { tool_calls: [toolCallEndDelta(event, argumentsAlreadyStreamed)] }, finishReason: null }));
          } else if (type === "done") {
            if (isRecord(event.message)) finalMessage = event.message;
            send(chunk({ completion, created, model: args.model, delta: {}, finishReason: finishReason(finalMessage ?? {}), usage: usagePayload(finalMessage ?? {}) }));
          } else if (type === "error") {
            send(errorChunk({ completion, created, model: args.model, message: "Provider request failed." }));
          }
        }
      } catch {
        send(errorChunk({ completion, created, model: args.model, message: "Provider request failed." }));
      } finally {
        done();
        controller.close();
      }
    },
  });
}

function routingPayload(decision: RoutingDecision): Record<string, unknown> {
  return {
    requested_model: "dari/routing",
    selected_model: decision.selectedModel,
    reason: decision.reason,
  };
}

function chunk(args: {
  completion: string;
  created: number;
  model: string;
  delta: Record<string, unknown>;
  finishReason: string | null;
  routing?: RoutingDecision;
  usage?: Record<string, unknown>;
}): Record<string, unknown> {
  return {
    id: args.completion,
    object: "chat.completion.chunk",
    created: args.created,
    model: args.model,
    choices: [{ index: 0, delta: args.delta, finish_reason: args.finishReason }],
    ...(args.routing ? { dari_routing: routingPayload(args.routing) } : {}),
    ...(args.usage ? { usage: args.usage } : {}),
  };
}

function errorChunk(args: { completion: string; created: number; model: string; message: string }): Record<string, unknown> {
  return {
    id: args.completion,
    object: "chat.completion.chunk",
    created: args.created,
    model: args.model,
    choices: [{ index: 0, delta: {}, finish_reason: "error" }],
    error: { message: args.message, type: "server_error", code: "provider_execution_failed" },
  };
}

function assistantMessagePayload(message: Record<string, unknown>): Record<string, unknown> {
  const textParts: string[] = [];
  const toolCalls: Array<Record<string, unknown>> = [];
  const content = message.content;
  if (Array.isArray(content)) {
    for (const item of content) {
      if (!isRecord(item)) continue;
      if (item.type === "text" && typeof item.text === "string") textParts.push(item.text);
      if (item.type === "toolCall") toolCalls.push(toolCallMessage(item, toolCalls.length));
    }
  }
  return {
    role: "assistant",
    content: toolCalls.length > 0 && textParts.length === 0 ? null : textParts.join(""),
    ...(toolCalls.length > 0 ? { tool_calls: toolCalls } : {}),
  };
}

function toolCallMessage(item: Record<string, unknown>, index: number): Record<string, unknown> {
  return {
    id: typeof item.id === "string" && item.id ? item.id : `call_${index}`,
    type: "function",
    function: {
      name: typeof item.name === "string" ? item.name : "tool",
      arguments: JSON.stringify(isRecord(item.arguments) ? item.arguments : {}),
    },
  };
}

function usagePayload(message: Record<string, unknown>): Record<string, unknown> {
  const usage = isRecord(message.usage) ? message.usage : {};
  const input = numeric(usage.input);
  const cacheRead = numeric(usage.cacheRead);
  const cacheWrite = numeric(usage.cacheWrite);
  const prompt = input + cacheRead + cacheWrite;
  const completion = numeric(usage.output);
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: numeric(usage.totalTokens) || prompt + completion,
    ...(cacheRead || cacheWrite
      ? { prompt_tokens_details: { cached_tokens: cacheRead, cache_write_tokens: cacheWrite } }
      : {}),
  };
}

function finishReason(message: Record<string, unknown>): string {
  if (message.stopReason === "length") return "length";
  if (message.stopReason === "toolUse") return "tool_calls";
  if (message.stopReason === "error" || message.stopReason === "aborted") return "error";
  return "stop";
}

function completionId(id: string): string {
  return `chatcmpl-${id}`;
}

function createdSeconds(message: Record<string, unknown>): number {
  return typeof message.timestamp === "number" && message.timestamp > 0 ? Math.floor(message.timestamp / 1000) : Math.floor(Date.now() / 1000);
}

function toolCallStartDelta(event: Record<string, unknown>): Record<string, unknown> {
  return {
    index: eventIndex(event),
    id: typeof event.toolCallId === "string" ? event.toolCallId : undefined,
    type: "function",
    function: { name: typeof event.toolName === "string" ? event.toolName : "tool", arguments: "" },
  };
}

function toolCallArgumentsDelta(event: Record<string, unknown>): Record<string, unknown> {
  return { index: eventIndex(event), function: { arguments: String(event.delta ?? "") } };
}

function toolCallEndDelta(event: Record<string, unknown>, argumentsAlreadyStreamed: boolean): Record<string, unknown> {
  const toolCall = isRecord(event.toolCall) ? event.toolCall : {};
  const functionDelta: Record<string, unknown> = {
    name: typeof toolCall.name === "string" ? toolCall.name : "tool",
  };
  if (!argumentsAlreadyStreamed) {
    functionDelta.arguments = JSON.stringify(isRecord(toolCall.arguments) ? toolCall.arguments : {});
  }
  return {
    index: eventIndex(event),
    id: typeof toolCall.id === "string" ? toolCall.id : undefined,
    type: "function",
    function: functionDelta,
  };
}

function eventIndex(event: Record<string, unknown>): number {
  return typeof event.index === "number" ? event.index : typeof event.contentIndex === "number" ? event.contentIndex : 0;
}

function toolCallStreamKeys(event: Record<string, unknown>): string[] {
  const keys: string[] = [];
  if (typeof event.index === "number") keys.push(`index:${event.index}`);
  if (typeof event.contentIndex === "number") keys.push(`index:${event.contentIndex}`);
  if (typeof event.toolCallId === "string" && event.toolCallId) keys.push(`id:${event.toolCallId}`);
  if (isRecord(event.toolCall) && typeof event.toolCall.id === "string" && event.toolCall.id) keys.push(`id:${event.toolCall.id}`);
  return keys.length > 0 ? keys : ["index:0"];
}

function numeric(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : 0;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

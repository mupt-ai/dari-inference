import { isRecord } from "../types";
import type { RoutingDecision } from "../types";

export function chatCompletionResponse(args: {
  id: string;
  model: string;
  message: Record<string, unknown>;
  routing: RoutingDecision;
  conversationId?: string;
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
    dari_routing: routingPayload(args.routing, args.conversationId),
  };
}

export function sseStream(args: {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  conversationId?: string;
  // Invoked exactly once when the stream finishes: with the final message on
  // success, a provider error message plus errored=true when available, or
  // null + errored=false when the client disconnected (cancel) first.
  onFinal?: (finalMessage: Record<string, unknown> | null, errored: boolean) => void;
  // Optional terminal barrier. Streaming deltas are unaffected, but [DONE]
  // and EOF are held until this settles.
  beforeClose?: (finalMessage: Record<string, unknown> | null, errored: boolean) => Promise<void> | void;
}): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const completion = completionId(args.id);
  const created = Math.floor(Date.now() / 1000);
  let finalized = false;
  let lastMessage: Record<string, unknown> | null = null;
  let errored = false;
  const finalize = (message: Record<string, unknown> | null) => {
    if (finalized) return;
    finalized = true;
    args.onFinal?.(message, errored);
  };

  return new ReadableStream({
    cancel() {
      // Client disconnected. If the provider already finished (the done event
      // set lastMessage), the generation completed and was billed — report it
      // as completed; a prefix entry the client never echoes back is harmless.
      // Only a disconnect mid-generation (lastMessage still null) is aborted:
      // the reply never reached the client, so the next request's history
      // cannot contain it.
      finalize(lastMessage);
    },
    async start(controller) {
      const send = (value: unknown) => controller.enqueue(encoder.encode(`data: ${JSON.stringify(value)}\n\n`));
      const done = () => controller.enqueue(encoder.encode("data: [DONE]\n\n"));

      send(chunk({ completion, created, model: args.model, delta: {}, finishReason: null, routing: args.routing, conversationId: args.conversationId }));
      send(chunk({ completion, created, model: args.model, delta: { role: "assistant" }, finishReason: null }));

      let finalMessage: Record<string, unknown> | null = null;
      let terminalError: Record<string, unknown> | null = null;
      const argumentDeltaSeen = new Set<string>();
      const toolCallIdsSeen = new Set<string>();
      const toolCallNamesSeen = new Set<string>();
      const toolCallIndexes = new Map<string, number>();
      let nextToolCallIndex = 0;
      const streamIndexFor = (event: Record<string, unknown>): number => {
        const keys = toolCallStreamKeys(event);
        for (const key of keys) {
          const existing = toolCallIndexes.get(key);
          if (existing !== undefined) return existing;
        }
        const index = typeof event.index === "number" ? event.index : nextToolCallIndex++;
        nextToolCallIndex = Math.max(nextToolCallIndex, index + 1);
        for (const key of keys) toolCallIndexes.set(key, index);
        return index;
      };
      const markKeys = (event: Record<string, unknown>, target: Set<string>) => {
        for (const key of toolCallStreamKeys(event)) target.add(key);
      };

      try {
        for await (const event of args.events) {
          const type = event.type;
          if (type === "text_delta" && typeof event.delta === "string" && event.delta) {
            send(chunk({ completion, created, model: args.model, delta: { content: event.delta }, finishReason: null }));
          } else if (type === "toolcall_start") {
            const index = streamIndexFor(event);
            const delta = toolCallStartDelta(event, index);
            if (typeof delta.id === "string" && delta.id) markKeys(event, toolCallIdsSeen);
            if (toolCallNameFromEvent(event)) markKeys(event, toolCallNamesSeen);
            send(chunk({ completion, created, model: args.model, delta: { tool_calls: [delta] }, finishReason: null }));
          } else if (type === "toolcall_delta" && typeof event.delta === "string" && event.delta) {
            const index = streamIndexFor(event);
            markKeys(event, argumentDeltaSeen);
            send(chunk({ completion, created, model: args.model, delta: { tool_calls: [toolCallArgumentsDelta(event, index)] }, finishReason: null }));
          } else if (type === "toolcall_end" && isRecord(event.toolCall)) {
            const index = streamIndexFor(event);
            const keys = toolCallStreamKeys(event);
            const delta = toolCallEndDelta(event, index, {
              includeArguments: !keys.some((key) => argumentDeltaSeen.has(key)),
              includeId: !keys.some((key) => toolCallIdsSeen.has(key)),
              includeName: !keys.some((key) => toolCallNamesSeen.has(key)),
            });
            if (toolCallDeltaHasPayload(delta)) {
              send(chunk({ completion, created, model: args.model, delta: { tool_calls: [delta] }, finishReason: null }));
            }
          } else if (type === "done") {
            if (isRecord(event.message)) finalMessage = event.message;
            lastMessage = finalMessage;
            send(chunk({ completion, created, model: args.model, delta: {}, finishReason: finishReason(finalMessage ?? {}), usage: usagePayload(finalMessage ?? {}) }));
          } else if (type === "error") {
            errored = true;
            terminalError = providerErrorFromEvent(event) ?? terminalError;
            send(errorChunk({ completion, created, model: args.model, message: "Provider request failed." }));
          }
        }
      } catch (error) {
        lastMessage = null;
        errored = true;
        terminalError = providerErrorFromCaught(error) ?? terminalError;
        send(errorChunk({ completion, created, model: args.model, message: "Provider request failed." }));
      } finally {
        // Reaching here with no final message means the provider stream ended
        // without a done event — a provider-side anomaly, not a client
        // disconnect (disconnects arrive via cancel(), which already
        // finalized).
        if (lastMessage === null) errored = true;
        try {
          await args.beforeClose?.(lastMessage ?? terminalError, errored);
        } catch (error) {
          console.error("stream finalization barrier failed", error);
        }
        // cancel() already finalized the response and the controller is no
        // longer writable. This is common when a client times out while a
        // speculative stream waits at its terminal persistence barrier.
        if (finalized) return;
        done();
        controller.close();
        finalize(lastMessage ?? terminalError);
      }
    },
  });
}

function routingPayload(decision: RoutingDecision, conversationId?: string): Record<string, unknown> {
  return {
    requested_model: "dari/routing",
    selected_model: decision.selectedModel,
    reason: decision.reason,
    ...(conversationId ? { conversation_id: conversationId } : {}),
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
  conversationId?: string;
}): Record<string, unknown> {
  return {
    id: args.completion,
    object: "chat.completion.chunk",
    created: args.created,
    model: args.model,
    choices: [{ index: 0, delta: args.delta, finish_reason: args.finishReason }],
    ...(args.routing ? { dari_routing: routingPayload(args.routing, args.conversationId) } : {}),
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

function providerErrorFromEvent(event: Record<string, unknown>): Record<string, unknown> | null {
  if (isRecord(event.error)) {
    const message = stringValue(event.error.errorMessage) ?? stringValue(event.error.message);
    return event.error.stopReason === "error" || event.error.stopReason === "aborted"
      ? event.error
      : { ...event.error, stopReason: "error", errorMessage: message ?? "Provider request failed.", content: [] };
  }
  const message = stringValue(event.error) ?? stringValue(event.errorMessage) ?? stringValue(event.message);
  return message ? { stopReason: "error", errorMessage: message, content: [] } : null;
}

function providerErrorFromCaught(error: unknown): Record<string, unknown> | null {
  const message = error instanceof Error ? error.message : typeof error === "string" ? error : undefined;
  return message ? { stopReason: "error", errorMessage: message, content: [] } : null;
}

export function assistantMessagePayload(message: Record<string, unknown>): Record<string, unknown> {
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

function toolCallStartDelta(event: Record<string, unknown>, index: number): Record<string, unknown> {
  const toolCall = toolCallFromEvent(event);
  const id = stringValue(event.toolCallId) ?? stringValue(toolCall.id);
  const name = toolCallNameFromEvent(event) ?? "tool";
  return {
    index,
    ...(id ? { id } : {}),
    type: "function",
    function: { name, arguments: "" },
  };
}

function toolCallArgumentsDelta(event: Record<string, unknown>, index: number): Record<string, unknown> {
  return { index, function: { arguments: String(event.delta ?? "") } };
}

function toolCallEndDelta(
  event: Record<string, unknown>,
  index: number,
  options: { includeArguments: boolean; includeId: boolean; includeName: boolean },
): Record<string, unknown> {
  const toolCall = toolCallFromEvent(event);
  const id = stringValue(toolCall.id);
  const name = stringValue(toolCall.name);
  const functionDelta: Record<string, unknown> = {};
  if (options.includeName && name) functionDelta.name = name;
  if (options.includeArguments) {
    functionDelta.arguments = JSON.stringify(isRecord(toolCall.arguments) ? toolCall.arguments : {});
  }
  return {
    index,
    ...(options.includeId && id ? { id } : {}),
    ...((options.includeId && id) || (options.includeName && name) ? { type: "function" } : {}),
    ...(Object.keys(functionDelta).length > 0 ? { function: functionDelta } : {}),
  };
}

function toolCallDeltaHasPayload(delta: Record<string, unknown>): boolean {
  return Boolean(delta.id || delta.type || (isRecord(delta.function) && Object.keys(delta.function).length > 0));
}

function toolCallStreamKeys(event: Record<string, unknown>): string[] {
  const keys: string[] = [];
  const toolCall = toolCallFromEvent(event);
  if (typeof event.index === "number") keys.push(`index:${event.index}`);
  if (typeof event.contentIndex === "number") keys.push(`content:${event.contentIndex}`);
  if (typeof event.toolCallId === "string" && event.toolCallId) keys.push(`id:${event.toolCallId}`);
  if (typeof toolCall.id === "string" && toolCall.id) keys.push(`id:${toolCall.id}`);
  return keys.length > 0 ? keys : ["unknown"];
}

function toolCallFromEvent(event: Record<string, unknown>): Record<string, unknown> {
  if (isRecord(event.toolCall)) return event.toolCall;
  const partial = isRecord(event.partial) ? event.partial : {};
  const content = Array.isArray(partial.content) ? partial.content : [];
  const contentIndex = typeof event.contentIndex === "number" ? event.contentIndex : typeof event.index === "number" ? event.index : undefined;
  const item = contentIndex === undefined ? undefined : content[contentIndex];
  return isRecord(item) && item.type === "toolCall" ? item : {};
}

function toolCallNameFromEvent(event: Record<string, unknown>): string | undefined {
  const toolCall = toolCallFromEvent(event);
  return stringValue(event.toolName) ?? stringValue(toolCall.name);
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function numeric(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : 0;
}

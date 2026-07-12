import { encodeProviderContinuationState } from "./interaction/provider_continuation_state";
import type { InteractionOutput } from "./interaction/types";
import { isRecord } from "./types";
import type { ResolvedRouter, RoutingDecision } from "./types";

type ResponseToolKind = "function" | "custom";
type ResponseToolKinds = Record<string, ResponseToolKind>;

export function responsesResponse(args: {
  id: string;
  model: string;
  output: InteractionOutput;
  routing: RoutingDecision;
  conversationId?: string;
}): Record<string, unknown> {
  const responseId = args.output.responseId ?? `resp_${args.id}`;
  return {
    id: responseId,
    object: "response",
    created_at: Math.floor(args.output.createdAtMs / 1000),
    status: "completed",
    model: args.model,
    output: interactionResponseOutputItems(args.output),
    usage: responsesUsage(args.output),
    parallel_tool_calls: true,
    dari_routing: routingPayload(args.routing, args.conversationId),
  };
}

export function responsesSseStream(args: {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  conversationId?: string;
  toolKinds?: ResponseToolKinds;
  onFinal?: (finalMessage: Record<string, unknown> | null, errored: boolean) => void;
}): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const responseId = `resp_${args.id}`;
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
      finalize(lastMessage);
    },
    async start(controller) {
      const send = (event: string, value: Record<string, unknown>) => {
        controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify({ type: event, ...value })}\n\n`));
      };
      const createdAt = Math.floor(Date.now() / 1000);
      let text = "";
      let messageItemId: string | null = null;
      let messageOutputIndex: number | null = null;
      let nextOutputIndex = 0;
      let finalMessage: Record<string, unknown> | null = null;
      let terminalError: Record<string, unknown> | null = null;
      let terminalSent = false;
      const toolCallBuffers = new Map<string, Record<string, unknown>>();
      const outputItems: Array<Record<string, unknown>> = [];

      send("response.created", {
        response: {
          id: responseId,
          object: "response",
          created_at: createdAt,
          status: "in_progress",
          model: args.model,
          output: [],
          dari_routing: routingPayload(args.routing, args.conversationId),
        },
      });

      const sendFailure = (errorMessage = "Provider request failed.") => {
        if (terminalSent) return;
        terminalSent = true;
        errored = true;
        send("response.failed", {
          response: {
            id: responseId,
            object: "response",
            created_at: createdAt,
            status: "failed",
            model: args.model,
            error: { message: errorMessage, type: "server_error", code: "provider_execution_failed" },
            output: outputItems,
            usage: responsesUsage(finalMessage ?? {}),
            dari_routing: routingPayload(args.routing, args.conversationId),
          },
        });
      };

      const sendCompleted = () => {
        if (terminalSent) return;
        terminalSent = true;
        send("response.completed", {
          response: {
            id: responseId,
            object: "response",
            created_at: createdAt,
            status: "completed",
            model: args.model,
            output: outputItems.length ? outputItems : finalMessage ? responseOutputItems(finalMessage, args.toolKinds) : [],
            usage: responsesUsage(finalMessage ?? {}),
            dari_routing: routingPayload(args.routing, args.conversationId),
          },
        });
      };

      try {
        for await (const event of args.events) {
          const type = event.type;
          if (type === "text_delta" && typeof event.delta === "string" && event.delta) {
            if (!messageItemId) {
              messageItemId = `msg_${args.id}`;
              messageOutputIndex = nextOutputIndex++;
              outputItems[messageOutputIndex] = responseMessageItem(messageItemId, "");
              send("response.output_item.added", {
                output_index: messageOutputIndex,
                item: { type: "message", role: "assistant", id: messageItemId, content: [] },
              });
            }
            text += event.delta;
            send("response.output_text.delta", {
              item_id: messageItemId,
              output_index: messageOutputIndex ?? 0,
              content_index: 0,
              delta: event.delta,
            });
          } else if (type === "toolcall_start" || type === "toolcall_delta" || type === "toolcall_end") {
            bufferToolCallEvent(toolCallBuffers, event);
            if (type === "toolcall_end") {
              const item = responseToolCallFromEvent(event, toolCallBuffers, args.toolKinds);
              if (item) {
                const outputIndex = nextOutputIndex++;
                outputItems[outputIndex] = item;
                send("response.output_item.added", { output_index: outputIndex, item });
                send("response.output_item.done", { output_index: outputIndex, item });
              }
            }
          } else if (type === "done") {
            if (isRecord(event.message)) finalMessage = event.message;
            lastMessage = finalMessage;
            if (text) {
              const outputIndex: number = messageOutputIndex ?? nextOutputIndex++;
              messageOutputIndex = outputIndex;
              const item = responseMessageItem(messageItemId ?? `msg_${args.id}`, text);
              outputItems[outputIndex] = item;
              send("response.output_item.done", {
                output_index: outputIndex,
                item,
              });
            }
            if (finalMessage?.stopReason === "error" || finalMessage?.stopReason === "aborted") {
              errored = true;
              terminalError = finalMessage;
              sendFailure(stringValue(finalMessage.errorMessage) ?? "Provider request failed.");
            } else {
              sendCompleted();
            }
          } else if (type === "error") {
            errored = true;
            terminalError = providerErrorFromEvent(event) ?? terminalError;
            sendFailure(stringValue(terminalError?.errorMessage) ?? "Provider request failed.");
            break;
          }
        }
        if (!terminalSent) {
          terminalError = terminalError ?? { stopReason: "error", errorMessage: "Provider stream ended without a terminal event.", content: [] };
          sendFailure("Provider stream ended without a terminal event.");
        }
      } catch (error) {
        lastMessage = null;
        errored = true;
        terminalError = providerErrorFromCaught(error) ?? terminalError;
        sendFailure(stringValue(terminalError?.errorMessage) ?? "Provider request failed.");
      } finally {
        controller.close();
        if (lastMessage === null) errored = true;
        finalize(lastMessage ?? terminalError);
      }
    },
  });
}

export function codexModelsResponse(router?: Pick<ResolvedRouter, "enabled_models" | "routing_strategy" | "zdr">): Record<string, unknown> {
  const enabledModels = router?.enabled_models ?? [];
  const providers = Array.from(new Set(enabledModels.map((model) => model.split("/", 1)[0]).filter(Boolean))).sort();
  return {
    object: "list",
    data: [
      {
        id: "dari/routing",
        object: "model",
        created: 0,
        owned_by: "dari",
        slug: "dari/routing",
        display_name: "Dari Routing",
        description: "Routes Codex HTTP Responses requests through the configured Dari model router.",
        visibility: "list",
        supported_in_api: true,
        priority: 0,
        shell_type: "shell_command",
        input_modalities: ["text", "image"],
        supports_parallel_tool_calls: true,
        supports_search_tool: false,
        supports_reasoning_summaries: false,
        default_reasoning_summary: "none",
        support_verbosity: false,
        use_responses_lite: false,
        experimental_supported_tools: [],
        dari_capabilities: {
          enabled_models: enabledModels,
          providers,
          routing_strategy: router?.routing_strategy ?? null,
          zdr: router?.zdr === true,
          protocols: {
            openai_chat_completions: true,
            openai_responses_http: true,
            openai_responses_websocket: false,
            anthropic_messages: false,
          },
          state: {
            full_context_http: true,
            prompt_cache_key: true,
            previous_response_id: false,
          },
          tools: {
            local_function_tools: true,
            namespace_tools: true,
            hosted_web_search: false,
            hosted_image_generation: false,
            hosted_file_search: false,
            hosted_code_interpreter: false,
            hosted_computer_use: false,
            provider_hosted_mcp_call: false,
          },
        },
      },
    ],
  };
}

export function responseToolKindsFromTools(tools: unknown): ResponseToolKinds {
  const result: ResponseToolKinds = {};
  collectResponseToolKinds(result, tools, undefined);
  return result;
}

function collectResponseToolKinds(result: ResponseToolKinds, tools: unknown, namespace: string | undefined): void {
  if (!Array.isArray(tools)) return;
  for (const tool of tools) {
    if (!isRecord(tool)) continue;
    const type = typeof tool.type === "string" ? tool.type : "";
    if (type === "namespace") {
      const ns = typeof tool.name === "string" && tool.name ? tool.name : namespace;
      collectResponseToolKinds(result, tool.tools, ns);
      continue;
    }
    if (type !== "function" && type !== "custom") continue;
    const fn = isRecord(tool.function) ? tool.function : tool;
    if (typeof fn.name !== "string" || !fn.name) continue;
    result[flattenToolName(namespace, fn.name)] = type;
  }
}

function toolArgumentsString(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === undefined || value === null) return "{}";
  try {
    return JSON.stringify(value);
  } catch {
    return "{}";
  }
}

function responseOutputItems(message: Record<string, unknown>, toolKinds: ResponseToolKinds = {}): Array<Record<string, unknown>> {
  const output: Array<Record<string, unknown>> = [];
  const content = Array.isArray(message.content) ? message.content : [];
  let text = "";
  for (const item of content) {
    if (!isRecord(item)) continue;
    if (item.type === "text" && typeof item.text === "string") text += item.text;
    if (item.type === "toolCall") output.push(responseToolCallItem(item, output.length, toolKinds));
  }
  if (text || output.length === 0) output.unshift(responseMessageItem(`msg_${stringValue(message.responseId) ?? "0"}`, text));
  return output;
}

function interactionResponseOutputItems(output: InteractionOutput): Array<Record<string, unknown>> {
  const items: Array<Record<string, unknown>> = [];
  for (const item of output.items) {
    if (item.type === "message") {
      const text = item.content.filter((part) => part.type === "text").map((part) => part.text).join("");
      items.push(responseMessageItem(item.id ?? `msg_${output.responseId ?? items.length}`, text));
      continue;
    }
    if (item.type === "reasoning") {
      items.push({
        type: "reasoning",
        ...(item.id ? { id: item.id } : {}),
        summary: item.summary.map((text) => ({ type: "summary_text", text })),
        ...(item.content.length
          ? { content: item.content.map((text) => ({ type: "reasoning_text", text })) }
          : {}),
        ...(item.continuation
          ? { encrypted_content: encodeProviderContinuationState(item.continuation) }
          : {}),
      });
      continue;
    }
    items.push(interactionResponseToolCall(item));
  }
  if (items.length === 0) items.push(responseMessageItem(`msg_${output.responseId ?? "0"}`, ""));
  return items;
}

function interactionResponseToolCall(
  item: Extract<InteractionOutput["items"][number], { type: "tool_call" }>
): Record<string, unknown> {
  const id = item.id ?? item.callId;
  if (item.kind === "custom") {
    return {
      type: "custom_tool_call",
      id,
      call_id: item.callId,
      name: item.namespace ? `${item.namespace}__${item.name}` : item.name,
      input: typeof item.input === "string" ? item.input : "",
    };
  }
  return {
    type: "function_call",
    id,
    call_id: item.callId,
    ...(item.namespace ? { namespace: item.namespace } : {}),
    name: item.name,
    arguments: toolArgumentsString(item.input),
  };
}

function responseMessageItem(id: string, text: string): Record<string, unknown> {
  return {
    type: "message",
    role: "assistant",
    id,
    content: [{ type: "output_text", text }],
  };
}

function responseToolCallItem(item: Record<string, unknown>, index: number, toolKinds: ResponseToolKinds = {}): Record<string, unknown> {
  const callId = typeof item.id === "string" && item.id ? item.id : `call_${index}`;
  const { namespace, name } = splitFlattenedToolName(typeof item.name === "string" && item.name ? item.name : "tool");
  if (toolKinds[typeof item.name === "string" ? item.name : name] === "custom") {
    return {
      type: "custom_tool_call",
      id: callId,
      call_id: callId,
      name: typeof item.name === "string" && item.name ? item.name : name,
      input: customToolInput(item.arguments),
    };
  }
  return {
    type: "function_call",
    id: callId,
    call_id: callId,
    ...(namespace ? { namespace } : {}),
    name,
    arguments: toolArgumentsString(item.arguments),
  };
}

function customToolInput(argumentsValue: unknown): string {
  if (isRecord(argumentsValue) && typeof argumentsValue.input === "string") return argumentsValue.input;
  if (typeof argumentsValue === "string") {
    try {
      const parsed: unknown = JSON.parse(argumentsValue);
      if (isRecord(parsed) && typeof parsed.input === "string") return parsed.input;
    } catch {
      return argumentsValue;
    }
    return argumentsValue;
  }
  return "";
}

function bufferToolCallEvent(buffers: Map<string, Record<string, unknown>>, event: Record<string, unknown>): void {
  const key = toolCallKey(event);
  const existing = buffers.get(key) ?? {};
  const toolCall = toolCallFromEvent(event);
  buffers.set(key, {
    ...existing,
    ...toolCall,
    id: stringValue(event.toolCallId) ?? stringValue(toolCall.id) ?? stringValue(existing.id),
    name: stringValue(event.toolName) ?? stringValue(toolCall.name) ?? stringValue(existing.name),
  });
}

function responseToolCallFromEvent(
  event: Record<string, unknown>,
  buffers: Map<string, Record<string, unknown>>,
  toolKinds: ResponseToolKinds = {}
): Record<string, unknown> | null {
  const buffered = buffers.get(toolCallKey(event)) ?? toolCallFromEvent(event);
  if (!isRecord(buffered)) return null;
  return responseToolCallItem(buffered, 0, toolKinds);
}

function toolCallKey(event: Record<string, unknown>): string {
  const toolCall = toolCallFromEvent(event);
  return stringValue(event.toolCallId) ?? stringValue(toolCall.id) ?? `index:${typeof event.index === "number" ? event.index : 0}`;
}

function toolCallFromEvent(event: Record<string, unknown>): Record<string, unknown> {
  if (isRecord(event.toolCall)) return event.toolCall;
  const partial = isRecord(event.partial) ? event.partial : {};
  const content = Array.isArray(partial.content) ? partial.content : [];
  const contentIndex = typeof event.contentIndex === "number" ? event.contentIndex : typeof event.index === "number" ? event.index : undefined;
  const item = contentIndex === undefined ? undefined : content[contentIndex];
  return isRecord(item) && item.type === "toolCall" ? item : {};
}

function responsesUsage(message: { usage?: unknown }): Record<string, unknown> {
  const usage = isRecord(message.usage) ? message.usage : {};
  const input = numeric(usage.input);
  const cacheRead = numeric(usage.cacheRead);
  const cacheWrite = numeric(usage.cacheWrite);
  const inputTokens = input + cacheRead + cacheWrite;
  const outputTokens = numeric(usage.output);
  return {
    input_tokens: inputTokens,
    input_tokens_details: cacheRead || cacheWrite ? { cached_tokens: cacheRead, cache_write_tokens: cacheWrite } : null,
    output_tokens: outputTokens,
    output_tokens_details: null,
    total_tokens: numeric(usage.totalTokens) || inputTokens + outputTokens,
  };
}

function routingPayload(decision: RoutingDecision, conversationId?: string): Record<string, unknown> {
  return {
    requested_model: "dari/routing",
    selected_model: decision.selectedModel,
    reason: decision.reason,
    ...(conversationId ? { conversation_id: conversationId } : {}),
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

function flattenToolName(namespace: string | undefined, name: string): string {
  return namespace ? `${namespace}__${name}` : name;
}

function splitFlattenedToolName(value: string): { namespace?: string; name: string } {
  const index = value.lastIndexOf("__");
  if (index <= 0 || index >= value.length - 2) return { name: value };
  return { namespace: value.slice(0, index), name: value.slice(index + 2) };
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function numeric(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : 0;
}

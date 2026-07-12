import { HttpError } from "./http/errors";
import { isRecord } from "./types";
import type {
  ChatCompletionRequest,
  ChatMessage,
  ReasoningEffort,
  ResponseFormat,
  ResolvedRouter,
  RoutingDecision,
} from "./types";

const HOSTED_TOOL_TYPES = new Set([
  "web_search",
  "web_search_preview",
  "file_search",
  "code_interpreter",
  "computer_use",
  "image_generation",
  "mcp_call",
]);

const UNSUPPORTED_INPUT_ITEM_TYPES = new Set([
  "web_search_call",
  "image_generation_call",
  "file_search_call",
  "code_interpreter_call",
  "computer_call",
  "mcp_call",
  "local_shell_call",
  "local_shell_call_output",
  "tool_search_call",
  "tool_search_output",
]);

type ResponseToolKind = "function" | "custom";
type ResponseToolKinds = Record<string, ResponseToolKind>;

export function responsesRequestToChatCompletion(payload: Record<string, unknown>): ChatCompletionRequest {
  if (payload.previous_response_id !== undefined) {
    throw new HttpError(
      400,
      "previous_response_id is not supported by this router endpoint; send full input context.",
      "invalid_request_error",
      "previous_response_id"
    );
  }

  const messages: ChatMessage[] = [];
  const instructions = optionalString(payload.instructions, "instructions");
  if (instructions) messages.push({ role: "system", content: instructions });

  appendResponseInput(messages, payload.input);

  const request: ChatCompletionRequest = {
    source_protocol: "openai_responses",
    model: optionalString(payload.model, "model"),
    messages,
    stream: payload.stream === true,
    prompt_cache_key: optionalString(payload.prompt_cache_key, "prompt_cache_key"),
    tools: responseToolsToChatTools(payload.tools),
    tool_choice: responseToolChoice(payload.tool_choice),
    reasoning: reasoningOptions(payload.reasoning),
    response_format: responseFormat(payload.text),
    metadata: responseMetadata(payload),
    user: optionalString(payload.user, "user"),
    routing: instructions ? { instructions } : undefined,
  };

  if (typeof payload.temperature === "number") request.temperature = payload.temperature;
  if (typeof payload.top_p === "number") request.top_p = payload.top_p;
  if (typeof payload.max_output_tokens === "number") request.max_completion_tokens = payload.max_output_tokens;
  if (typeof payload.max_completion_tokens === "number") request.max_completion_tokens = payload.max_completion_tokens;
  if (payload.stop !== undefined) request.stop = stopOption(payload.stop);

  return request;
}

export function responsesResponse(args: {
  id: string;
  model: string;
  message: Record<string, unknown>;
  routing: RoutingDecision;
  conversationId?: string;
  toolKinds?: ResponseToolKinds;
}): Record<string, unknown> {
  const responseId = responseIdFor(args.id, args.message);
  const output = responseOutputItems(args.message, args.toolKinds);
  return {
    id: responseId,
    object: "response",
    created_at: createdSeconds(args.message),
    status: "completed",
    model: args.model,
    output,
    usage: responsesUsage(args.message),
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

function appendResponseInput(messages: ChatMessage[], input: unknown): void {
  if (typeof input === "string") {
    messages.push({ role: "user", content: input });
    return;
  }
  if (!Array.isArray(input)) {
    throw new HttpError(400, "input must be a string or an array.", "invalid_request_error", "input");
  }
  for (const item of input) appendResponseInputItem(messages, item);
}

function appendResponseInputItem(messages: ChatMessage[], item: unknown): void {
  if (!isRecord(item)) {
    throw new HttpError(400, "input items must be objects.", "invalid_request_error", "input");
  }
  const type = typeof item.type === "string" ? item.type : "";
  if (UNSUPPORTED_INPUT_ITEM_TYPES.has(type)) {
    throw new HttpError(400, `Responses input item type '${type}' is not supported by this router MVP.`, "unsupported_response_item", "input");
  }
  if (type === "reasoning") return;
  if (type === "function_call") {
    const callId = requiredString(item.call_id ?? item.id, "input.function_call.call_id");
    const name = flattenToolName(optionalString(item.namespace, "input.function_call.namespace"), requiredString(item.name, "input.function_call.name"));
    messages.push({
      role: "assistant",
      content: null,
      tool_calls: [
        {
          id: callId,
          type: "function",
          function: {
            name,
            arguments: toolArgumentsString(item.arguments),
          },
        },
      ],
    });
    return;
  }
  if (type === "custom_tool_call") {
    const callId = requiredString(item.call_id ?? item.id, "input.custom_tool_call.call_id");
    messages.push({
      role: "assistant",
      content: null,
      tool_calls: [
        {
          id: callId,
          type: "function",
          function: {
            name: requiredString(item.name, "input.custom_tool_call.name"),
            arguments: JSON.stringify({ input: typeof item.input === "string" ? item.input : "" }),
          },
        },
      ],
    });
    return;
  }
  if (type === "function_call_output") {
    messages.push({
      role: "tool",
      tool_call_id: requiredString(item.call_id, "input.function_call_output.call_id"),
      content: outputToChatContent(item.output),
    });
    return;
  }
  if (type === "custom_tool_call_output") {
    messages.push({
      role: "tool",
      tool_call_id: requiredString(item.call_id, "input.custom_tool_call_output.call_id"),
      content: outputToChatContent(item.output),
    });
    return;
  }
  if (type === "message" || typeof item.role === "string") {
    const role = normalizeMessageRole(requiredString(item.role, "input.message.role"));
    messages.push({ role, content: responseContentToChat(item.content) });
    return;
  }
  throw new HttpError(400, `Responses input item type '${type || "unknown"}' is not supported by this router MVP.`, "unsupported_response_item", "input");
}

function responseContentToChat(content: unknown): ChatMessage["content"] {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  const parts: Array<Record<string, unknown>> = [];
  for (const part of content) {
    if (!isRecord(part)) continue;
    if ((part.type === "input_text" || part.type === "output_text" || part.type === "text") && typeof part.text === "string") {
      parts.push({ type: "text", text: part.text });
    } else if (part.type === "input_image") {
      const imageUrl = responseImageUrl(part);
      if (imageUrl) parts.push({ type: "image_url", image_url: { url: imageUrl } });
    }
  }
  return parts.length === 1 && parts[0].type === "text" ? String(parts[0].text) : parts;
}

function outputToChatContent(output: unknown): ChatMessage["content"] {
  if (typeof output === "string") return output;
  return responseContentToChat(output);
}

function responseToolsToChatTools(tools: unknown): Array<Record<string, unknown>> | undefined {
  if (tools === undefined) return undefined;
  if (!Array.isArray(tools)) {
    throw new HttpError(400, "tools must be an array.", "invalid_request_error", "tools");
  }
  const result: Array<Record<string, unknown>> = [];
  for (const tool of tools) appendResponseTool(result, tool, undefined);
  return result.length ? result : undefined;
}

function appendResponseTool(result: Array<Record<string, unknown>>, tool: unknown, namespace: string | undefined): void {
  if (!isRecord(tool)) {
    throw new HttpError(400, "tools entries must be objects.", "invalid_request_error", "tools");
  }
  const type = typeof tool.type === "string" ? tool.type : "";
  if (HOSTED_TOOL_TYPES.has(type)) {
    // Codex can include hosted provider tools such as web_search as capability
    // advertisements on otherwise normal turns. Pass 1 does not implement
    // hosted execution, so hide those declarations from the selected model
    // instead of failing basic Codex sessions. Actual hosted call/result input
    // items are still rejected above.
    return;
  }
  if (type === "namespace") {
    const ns = requiredString(tool.name, "tools.namespace.name");
    const nested = tool.tools;
    if (!Array.isArray(nested)) {
      throw new HttpError(400, "namespace tools must include a tools array.", "invalid_request_error", "tools");
    }
    for (const nestedTool of nested) appendResponseTool(result, nestedTool, ns);
    return;
  }
  if (type !== "function") {
    if (type !== "custom") {
      throw new HttpError(400, `Tool type '${type || "unknown"}' is not supported by this router MVP.`, "unsupported_tool", "tools");
    }
  }
  const fn = isRecord(tool.function) ? tool.function : tool;
  const name = flattenToolName(namespace, requiredString(fn.name, "tools.function.name"));
  result.push({
    type: "function",
    function: {
      name,
      ...(typeof fn.description === "string" ? { description: namespace ? `[${namespace}] ${fn.description}` : fn.description } : {}),
      parameters:
        type === "custom"
          ? customToolParameters()
          : isRecord(fn.parameters)
            ? fn.parameters
            : isRecord(fn.input_schema)
              ? fn.input_schema
              : { type: "object", properties: {} },
    },
  });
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

function customToolParameters(): Record<string, unknown> {
  return {
    type: "object",
    properties: {
      input: { type: "string" },
    },
    required: ["input"],
    additionalProperties: false,
  };
}

function responseToolChoice(value: unknown): string | Record<string, unknown> | undefined {
  if (value === undefined) return undefined;
  if (typeof value === "string") return value === "required" ? "required" : value;
  if (!isRecord(value)) return undefined;
  const type = typeof value.type === "string" ? value.type : "";
  if (type !== "function" && type !== "custom") return undefined;
  const source = isRecord(value.function) ? value.function : value;
  const name = requiredString(source.name, "tool_choice.name");
  const namespace = optionalString(source.namespace ?? value.namespace, "tool_choice.namespace");
  return { type: "function", function: { name: flattenToolName(namespace, name) } };
}

function responseImageUrl(part: Record<string, unknown>): string | undefined {
  if (typeof part.image_url === "string") return part.image_url;
  if (isRecord(part.image_url) && typeof part.image_url.url === "string") return part.image_url.url;
  if (typeof part.url === "string") return part.url;
  return undefined;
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

function reasoningOptions(value: unknown): ChatCompletionRequest["reasoning"] {
  if (!isRecord(value)) return undefined;
  const effort = value.effort;
  return typeof effort === "string" ? { effort: effort as ReasoningEffort } : undefined;
}

function responseFormat(text: unknown): ResponseFormat | undefined {
  if (!isRecord(text) || !isRecord(text.format)) return undefined;
  const format = text.format;
  if (format.type === "text") return { type: "text" };
  if (format.type === "json_object") return { type: "json_object" };
  if (format.type === "json_schema") {
    const name = typeof format.name === "string" && format.name ? format.name : "response";
    const schema = isRecord(format.schema) ? format.schema : {};
    return { type: "json_schema", json_schema: { name, schema, strict: format.strict === true } };
  }
  return undefined;
}

function responseMetadata(payload: Record<string, unknown>): Record<string, unknown> | undefined {
  const metadata: Record<string, unknown> = {};
  if (isRecord(payload.metadata)) Object.assign(metadata, payload.metadata);
  if (isRecord(payload.client_metadata)) metadata.client_metadata = payload.client_metadata;
  if (typeof payload.service_tier === "string") metadata.service_tier = payload.service_tier;
  return Object.keys(metadata).length ? metadata : undefined;
}

function stopOption(value: unknown): string | string[] | undefined {
  if (typeof value === "string") return value;
  if (Array.isArray(value) && value.every((item) => typeof item === "string")) return value;
  return undefined;
}

function normalizeMessageRole(role: string): string {
  if (role === "system" || role === "developer" || role === "user" || role === "assistant") return role;
  throw new HttpError(400, `Unsupported Responses message role '${role}'.`, "invalid_request_error", "input.role");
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

function responsesUsage(message: Record<string, unknown>): Record<string, unknown> {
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

function responseIdFor(id: string, message: Record<string, unknown>): string {
  return stringValue(message.responseId) ?? `resp_${id}`;
}

function createdSeconds(message: Record<string, unknown>): number {
  return typeof message.timestamp === "number" && message.timestamp > 0 ? Math.floor(message.timestamp / 1000) : Math.floor(Date.now() / 1000);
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

function optionalString(value: unknown, param: string): string | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value !== "string") {
    throw new HttpError(400, `${param} must be a string.`, "invalid_request_error", param);
  }
  return value;
}

function requiredString(value: unknown, param: string): string {
  if (typeof value === "string" && value.trim()) return value;
  throw new HttpError(400, `${param} must be a non-empty string.`, "invalid_request_error", param);
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function numeric(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : 0;
}

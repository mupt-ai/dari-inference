import { HttpError } from "../http/errors";
import { isRecord } from "../types";
import type { ChatCompletionRequest, ChatMessage, ReasoningEffort, ResponseFormat } from "../types";
import type {
  HardCapability,
  InteractionContent,
  InteractionItem,
  InteractionMessage,
  InteractionRequest,
  InteractionResponseFormat,
  InteractionTool,
  InteractionToolChoice,
} from "./types";
import { validateOpenAIChatRequest } from "./openai_chat_validation";

export function openAIChatToInteraction(request: ChatCompletionRequest): InteractionRequest {
  validateOpenAIChatRequest(request);

  const items: InteractionItem[] = [];
  const toolNames = new Map<string, string>();
  for (const message of request.messages ?? []) {
    if (message.role === "tool") {
      items.push({
        type: "tool_result",
        callId: message.tool_call_id ?? "",
        kind: "function",
        name: toolNames.get(message.tool_call_id ?? ""),
        output: messageContent(message.content),
        outputShape: contentShape(message.content),
        execution: "harness",
      });
      continue;
    }

    items.push({
      type: "message",
      role: message.role as InteractionMessage["role"],
      content: messageContent(message.content),
      contentShape: contentShape(message.content),
    });
    for (const toolCall of message.tool_calls ?? []) {
      const fn = toolCall.function as Record<string, unknown>;
      const callId = String(toolCall.id);
      const name = String(fn.name);
      toolNames.set(callId, name);
      items.push({
        type: "tool_call",
        callId,
        kind: "function",
        name,
        input: typeof fn.arguments === "string" || isRecord(fn.arguments) ? fn.arguments : undefined,
        execution: "harness",
      });
    }
  }

  const tools = chatTools(request.tools);
  const responseFormat = toInteractionResponseFormat(request.response_format);
  const reasoningEffort = request.reasoning_effort ?? request.reasoning?.effort;
  return {
    sourceProtocol: request.source_protocol ?? "openai_chat",
    model: request.model,
    items,
    tools,
    toolChoice: chatToolChoice(request.tool_choice),
    generation: {
      temperature: request.temperature,
      topP: request.top_p,
      maxOutputTokens: request.max_completion_tokens ?? request.max_tokens,
      stop: request.stop,
    },
    reasoning: reasoningEffort === undefined ? undefined : { effort: reasoningEffort },
    responseFormat,
    promptCacheKey: request.prompt_cache_key,
    requiredCapabilities: requiredCapabilities(items, tools, reasoningEffort, responseFormat),
    stream: request.stream === true,
    metadata: request.metadata,
    user: request.user,
    routing: request.routing,
  };
}

export function interactionToOpenAIChat(request: InteractionRequest): ChatCompletionRequest {
  const messages: ChatMessage[] = [];
  for (const item of request.items) {
    if (item.type === "reasoning") {
      throw new HttpError(500, "Reasoning items cannot be lowered through the Chat compatibility bridge.", "internal_protocol_error");
    }
    if (item.type === "tool_result") {
      if (item.kind !== "function") {
        throw new HttpError(500, "Custom tool results cannot be lowered through the Chat compatibility bridge.", "internal_protocol_error");
      }
      messages.push({
        role: "tool",
        tool_call_id: item.callId,
        ...chatContentField(item.output, item.outputShape),
      });
      continue;
    }
    if (item.type === "tool_call") {
      if (item.kind !== "function") {
        throw new HttpError(500, "Custom tool calls cannot be lowered through the Chat compatibility bridge.", "internal_protocol_error");
      }
      const previous = messages.at(-1);
      if (!previous || previous.role !== "assistant") {
        throw new HttpError(500, "A Chat tool call must follow an assistant message.", "internal_protocol_error");
      }
      previous.tool_calls = [
        ...(previous.tool_calls ?? []),
        {
          id: item.callId,
          type: "function",
          function: { name: item.name, ...(item.input !== undefined ? { arguments: item.input } : {}) },
        },
      ];
      continue;
    }
    messages.push({
      role: item.role,
      ...chatContentField(item.content, item.contentShape),
    });
  }

  return {
    source_protocol: request.sourceProtocol,
    model: request.model,
    messages,
    stream: request.stream,
    prompt_cache_key: request.promptCacheKey,
    tools: request.tools.length ? request.tools.map(interactionToolToChat) : undefined,
    tool_choice: interactionToolChoiceToChat(request.toolChoice),
    temperature: request.generation.temperature,
    top_p: request.generation.topP,
    max_completion_tokens: request.generation.maxOutputTokens,
    stop: request.generation.stop,
    reasoning_effort: request.reasoning?.effort,
    response_format: toChatResponseFormat(request.responseFormat),
    metadata: request.metadata,
    user: request.user,
    routing: request.routing,
  };
}

function contentShape(content: ChatMessage["content"]): InteractionMessage["contentShape"] {
  if (content === undefined) return "absent";
  if (content === null) return "null";
  return typeof content === "string" ? "string" : "parts";
}

function messageContent(content: ChatMessage["content"]): InteractionContent[] {
  if (typeof content === "string") return [{ type: "text", text: content }];
  if (!Array.isArray(content)) return [];
  return content.map((part) => {
    if (part.type === "text") return { type: "text", text: String(part.text) };
    const imageUrl = part.image_url as Record<string, unknown>;
    const detail = imageUrl.detail;
    return {
      type: "image",
      url: String(imageUrl.url),
      ...(detail === "auto" || detail === "low" || detail === "high" || detail === "original" ? { detail } : {}),
    };
  });
}

function chatContentField(
  content: InteractionContent[] | string | null,
  shape: InteractionMessage["contentShape"]
): Pick<ChatMessage, "content"> {
  if (shape === "absent") return {};
  if (shape === "null") return { content: null };
  if (shape === "string") {
    const text = Array.isArray(content) ? content.filter((part) => part.type === "text").map((part) => part.text).join("") : content;
    return { content: text ?? "" };
  }
  if (!Array.isArray(content)) return { content: content === null ? [] : [{ type: "text", text: content }] };
  return {
    content: content.map((part) =>
      part.type === "text"
        ? { type: "text", text: part.text }
        : { type: "image_url", image_url: { url: part.url, ...(part.detail ? { detail: part.detail } : {}) } }
    ),
  };
}

function chatTools(tools: ChatCompletionRequest["tools"]): InteractionTool[] {
  return (tools ?? []).map((tool) => {
    const fn = tool.function as Record<string, unknown>;
    return {
      kind: "function",
      name: String(fn.name),
      description: typeof fn.description === "string" ? fn.description : undefined,
      parameters: isRecord(fn.parameters) ? fn.parameters : undefined,
      strict: typeof fn.strict === "boolean" ? fn.strict : undefined,
      execution: "harness",
    };
  });
}

function interactionToolToChat(tool: InteractionTool): Record<string, unknown> {
  if (tool.kind !== "function") {
    throw new HttpError(500, "Custom tools cannot be lowered through the Chat compatibility bridge.", "internal_protocol_error");
  }
  return {
    type: "function",
    function: {
      name: tool.name,
      ...(tool.description !== undefined ? { description: tool.description } : {}),
      ...(tool.parameters !== undefined ? { parameters: tool.parameters } : {}),
      ...(tool.strict !== undefined ? { strict: tool.strict } : {}),
    },
  };
}

function chatToolChoice(choice: ChatCompletionRequest["tool_choice"]): InteractionToolChoice | undefined {
  if (typeof choice === "string") return choice as InteractionToolChoice;
  if (!isRecord(choice) || !isRecord(choice.function)) return undefined;
  return { kind: "function", name: String(choice.function.name) };
}

function interactionToolChoiceToChat(choice: InteractionToolChoice | undefined): ChatCompletionRequest["tool_choice"] {
  if (choice === undefined || typeof choice === "string") return choice;
  if (choice.kind !== "function") {
    throw new HttpError(500, "Custom tool choice cannot be lowered through the Chat compatibility bridge.", "internal_protocol_error");
  }
  return { type: "function", function: { name: choice.name } };
}

function toInteractionResponseFormat(format: ResponseFormat | undefined): InteractionResponseFormat | undefined {
  if (format === undefined || format.type !== "json_schema") return format;
  return { type: "json_schema", ...format.json_schema };
}

function toChatResponseFormat(format: InteractionResponseFormat | undefined): ResponseFormat | undefined {
  if (format === undefined || format.type !== "json_schema") return format;
  const { type: _, ...jsonSchema } = format;
  return { type: "json_schema", json_schema: jsonSchema };
}

function requiredCapabilities(
  items: InteractionItem[],
  tools: InteractionTool[],
  reasoningEffort: ReasoningEffort | undefined,
  responseFormat: InteractionResponseFormat | undefined
): HardCapability[] {
  const capabilities = new Set<HardCapability>();
  if (reasoningEffort !== undefined && reasoningEffort !== "off") capabilities.add("reasoning");
  if (items.some((item) => item.type === "message" && item.content.some((part) => part.type === "image"))) capabilities.add("image_input");
  if (tools.some((tool) => tool.kind === "function") || items.some((item) => (item.type === "tool_call" || item.type === "tool_result") && item.kind === "function")) {
    capabilities.add("function_tools");
  }
  if (tools.some((tool) => tool.kind === "custom") || items.some((item) => (item.type === "tool_call" || item.type === "tool_result") && item.kind === "custom")) {
    capabilities.add("custom_tools");
  }
  if (responseFormat !== undefined && responseFormat.type !== "text") capabilities.add("structured_output");
  return [...capabilities];
}

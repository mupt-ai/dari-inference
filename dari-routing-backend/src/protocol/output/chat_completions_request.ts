import type {
  ChatCompletionRequest,
  ChatMessage,
  ResponseFormat,
} from "@dari/router-core";

import {
  decodeUntrustedProviderContinuationState,
  encodeProviderContinuationState,
} from "../../interaction/provider_continuation_state";
import { toolWireName } from "../../interaction/tool_identity";
import type {
  InteractionContent,
  InteractionMessage,
  InteractionRequest,
  InteractionResponseFormat,
  InteractionTool,
  InteractionToolChoice,
} from "../../interaction/types";
import { chatReasoningDetailId } from "./chat_reasoning_detail";

// The routing selector still consumes a Chat-shaped projection. This adapter is
// intentionally output-only: canonical interaction history remains the source
// of truth for provider execution.
export function interactionToChatCompletions(request: InteractionRequest): ChatCompletionRequest {
  const messages: ChatMessage[] = [];
  if (request.instructions) messages.push({ role: "system", content: request.instructions });
  for (const item of request.items) {
    if (item.type === "reasoning") {
      const readable = [...item.summary, ...item.content].join("\n");
      let assistant = messages.at(-1);
      if (!assistant || assistant.role !== "assistant" || hasAssistantContent(assistant)) {
        assistant = { role: "assistant", content: null };
        messages.push(assistant);
      }
      if (readable) {
        assistant.reasoning_content = appendReasoningText(assistant.reasoning_content, readable);
      }
      if (item.continuation) {
        assistant.reasoning_details = [
          ...(assistant.reasoning_details ?? []),
          {
            type: "reasoning.encrypted",
            id: "",
            data: encodeProviderContinuationState(item.continuation),
          },
        ];
      }
      continue;
    }
    if (item.type === "tool_result") {
      messages.push({
        role: "tool",
        tool_call_id: item.callId,
        ...chatContentField(item.output, item.outputShape),
      });
      continue;
    }
    if (item.type === "tool_call") {
      let previous = messages.at(-1);
      if (!previous || previous.role !== "assistant") {
        previous = { role: "assistant", content: null };
        messages.push(previous);
      }
      previous.tool_calls = [
        ...(previous.tool_calls ?? []),
        {
          id: item.callId,
          type: "function",
          function: {
            name: toolWireName(item.namespace, item.name),
            ...(item.input !== undefined
              ? { arguments: item.kind === "custom" ? JSON.stringify({ input: String(item.input) }) : item.input }
              : {}),
          },
        },
      ];
      continue;
    }
    if (item.type === "hosted_tool_call") {
      let previous = messages.at(-1);
      if (!previous || previous.role !== "assistant") {
        previous = { role: "assistant", content: null };
        messages.push(previous);
      }
      previous.tool_calls = [
        ...(previous.tool_calls ?? []),
        {
          id: item.id,
          type: "function",
          function: {
            name: item.tool,
            arguments: item.payload,
          },
        },
      ];
      continue;
    }
    const content = chatContentField(item.content, item.contentShape);
    const previous = messages.at(-1);
    if (item.role === "assistant" && previous?.role === "assistant" && isReasoningCarrier(previous)) {
      if ("content" in content) previous.content = content.content;
      else delete previous.content;
      continue;
    }
    messages.push({ role: item.role, ...content });
  }
  assignReasoningDetailIds(messages);

  return {
    source_protocol: request.sourceProtocol,
    model: request.model,
    messages,
    stream: request.stream,
    prompt_cache_key: request.promptCacheKey,
    tools: request.tools.length ? request.tools.map(interactionToolToChat) : undefined,
    tool_choice: interactionToolChoiceToChat(request.toolChoice),
    parallel_tool_calls: request.parallelToolCalls,
    temperature: request.generation.temperature,
    top_p: request.generation.topP,
    max_completion_tokens: request.generation.maxOutputTokens,
    stop: request.generation.stop,
    reasoning_effort: request.reasoning?.effort,
    response_format: toChatResponseFormat(request.responseFormat),
    metadata: request.metadata,
    user: request.user,
  };
}

function assignReasoningDetailIds(messages: ChatMessage[]): void {
  for (const message of messages) {
    if (message.role !== "assistant" || !message.reasoning_details?.length) continue;
    const toolCallIds = (message.tool_calls ?? []).flatMap((call) =>
      typeof call.id === "string" && call.id ? [call.id] : []
    );
    const usedIds = new Set<string>();
    for (const [index, detail] of message.reasoning_details.entries()) {
      if (typeof detail.data !== "string") continue;
      const continuation = decodeUntrustedProviderContinuationState(detail.data);
      if (!continuation) continue;
      detail.id = chatReasoningDetailId(continuation, index, toolCallIds, usedIds);
    }
  }
}

function hasAssistantContent(message: ChatMessage): boolean {
  if (typeof message.content === "string") return message.content.length > 0;
  return Array.isArray(message.content) && message.content.length > 0;
}

function isReasoningCarrier(message: ChatMessage): boolean {
  return !message.tool_calls?.length
    && !hasAssistantContent(message)
    && (message.reasoning_content !== undefined || Boolean(message.reasoning_details?.length));
}

function appendReasoningText(current: string | undefined, text: string): string {
  return current ? `${current}\n${text}` : text;
}

export function appendChatText(content: ChatMessage["content"], text: string): ChatMessage["content"] {
  if (!text) return content ?? null;
  if (typeof content === "string") return content ? `${content}\n${text}` : text;
  if (Array.isArray(content)) return [...content, { type: "text", text }];
  return text;
}

function chatContentField(
  content: InteractionContent[] | string | null,
  shape: InteractionMessage["contentShape"]
): Pick<ChatMessage, "content"> {
  if (shape === "absent") return {};
  if (shape === "null") return { content: null };
  if (shape === "string") {
    const text = Array.isArray(content)
      ? content.filter((part) => part.type === "text").map((part) => part.text).join("")
      : content;
    return { content: text ?? "" };
  }
  if (!Array.isArray(content)) {
    return { content: content === null ? [] : [{ type: "text", text: content }] };
  }
  return {
    content: content.map((part) =>
      part.type === "text"
        ? { type: "text", text: part.text }
        : part.type === "tool_reference"
        ? { type: "text", text: `Referenced tool: ${part.toolName}` }
        : {
            type: "image_url",
            image_url: {
              url: part.url,
              ...(part.detail !== undefined ? { detail: part.detail } : {}),
            },
          }
    ),
  };
}

function interactionToolToChat(tool: InteractionTool): Record<string, unknown> {
  if (tool.kind === "hosted") return { ...tool.config };
  if (tool.kind === "server_tool") {
    return { type: "function", function: { name: tool.name, description: tool.description ?? "" } };
  }
  return {
    type: "function",
    function: {
      name: toolWireName(tool.namespace, tool.name),
      ...(tool.description !== undefined ? { description: tool.description } : {}),
      ...(tool.kind === "custom"
        ? {
            parameters: {
              type: "object",
              properties: { input: { type: "string" } },
              required: ["input"],
              additionalProperties: false,
            },
          }
        : {
            ...(tool.parameters !== undefined ? { parameters: tool.parameters } : {}),
            ...(tool.strict !== undefined ? { strict: tool.strict } : {}),
          }),
    },
  };
}

function interactionToolChoiceToChat(
  choice: InteractionToolChoice | undefined
): ChatCompletionRequest["tool_choice"] {
  if (choice === undefined || typeof choice === "string") return choice;
  if (choice.kind === "hosted") {
    return { type: choice.type } as ChatCompletionRequest["tool_choice"];
  }
  return { type: "function", function: { name: toolWireName(choice.namespace, choice.name) } };
}

function toChatResponseFormat(format: InteractionResponseFormat | undefined): ResponseFormat | undefined {
  if (format === undefined || format.type !== "json_schema") return format;
  const { type: _, ...jsonSchema } = format;
  return { type: "json_schema", json_schema: jsonSchema };
}

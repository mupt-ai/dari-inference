import type { RoutingActivitySourceProtocol } from "@/lib/routingActivitySources";
import type { RoutingClientRequestFormat } from "@/lib/routingConversations";

export type ConversationInput = {
  role: string;
  text: string;
  toolCallId: string | null;
};

export type ConversationToolCall = {
  id: string | null;
  name: string;
  arguments: string | null;
};

export type ConversationOutput = {
  text: string;
  toolCalls: ConversationToolCall[];
};

export function latestConversationInput(
  payload: unknown,
  format: RoutingClientRequestFormat,
): ConversationInput | null {
  if (format === "interaction_request_v1") {
    return latestInteractionInput(payload);
  }
  return latestChatProjectionInput(payload);
}

function latestChatProjectionInput(payload: unknown): ConversationInput | null {
  const body = objectValue(payload);
  const messages = Array.isArray(body?.messages) ? body.messages : [];
  const message =
    [...messages]
      .reverse()
      .map(objectValue)
      .find((candidate) => {
        const role = stringValue(candidate?.role);
        return role === "user" || role === "tool";
      }) ?? objectValue(messages.at(-1));
  if (!message) return null;
  return {
    role: stringValue(message.role) ?? "input",
    text: contentText(message.content),
    toolCallId: stringValue(message.tool_call_id),
  };
}

function latestInteractionInput(payload: unknown): ConversationInput | null {
  const body = objectValue(payload);
  const items = Array.isArray(body?.items) ? body.items : [];
  const candidates = [...items]
    .reverse()
    .map(objectValue)
    .filter((item): item is Record<string, unknown> => item !== null);
  const candidate =
    candidates.find((item) => {
      if (item.type === "tool_result") return true;
      return item.type === "message" && item.role === "user";
    }) ??
    candidates.find(
      (item) => item.type === "message" && item.role !== "assistant",
    );
  if (!candidate) {
    const instructions = stringValue(body?.instructions);
    return instructions
      ? { role: "instructions", text: instructions, toolCallId: null }
      : null;
  }
  if (candidate.type === "tool_result") {
    return {
      role: "tool",
      text: contentText(candidate.output),
      toolCallId: stringValue(candidate.callId),
    };
  }
  if (candidate.type === "message") {
    return {
      role: stringValue(candidate.role) ?? "input",
      text: contentText(candidate.content),
      toolCallId: null,
    };
  }
  return null;
}

export function conversationOutput(
  payload: unknown,
  format: RoutingActivitySourceProtocol,
): ConversationOutput | null {
  if (format === "openai_responses") return responsesOutput(payload);
  if (format === "anthropic_messages") return anthropicOutput(payload);
  return chatCompletionOutput(payload);
}

function chatCompletionOutput(payload: unknown): ConversationOutput | null {
  const body = objectValue(payload);
  const choices = Array.isArray(body?.choices) ? body.choices : [];
  const firstChoice = objectValue(choices[0]);
  const message = objectValue(firstChoice?.message);
  if (!message) return null;
  const toolCalls = Array.isArray(message.tool_calls)
    ? message.tool_calls.flatMap((value) => {
        const toolCall = objectValue(value);
        const fn = objectValue(toolCall?.function);
        const name = stringValue(fn?.name) ?? stringValue(toolCall?.name);
        if (!name) return [];
        return [
          {
            id: stringValue(toolCall?.id),
            name,
            arguments:
              stringValue(fn?.arguments) ?? stringValue(toolCall?.arguments),
          },
        ];
      })
    : [];
  return { text: contentText(message.content), toolCalls };
}

function responsesOutput(payload: unknown): ConversationOutput | null {
  const body = objectValue(payload);
  if (!body || !Array.isArray(body.output)) return null;
  const text: string[] = [];
  const toolCalls: ConversationToolCall[] = [];
  for (const value of body.output) {
    const item = objectValue(value);
    if (!item) continue;
    const type = stringValue(item.type);
    if (type === "message") {
      const content = contentText(item.content);
      if (content) text.push(content);
      continue;
    }
    if (type !== "function_call" && type !== "custom_tool_call") continue;
    const name = stringValue(item.name);
    if (!name) continue;
    toolCalls.push({
      id: stringValue(item.call_id) ?? stringValue(item.id),
      name,
      arguments:
        stringValue(item.arguments) ??
        stringValue(item.input) ??
        serializedObject(item.input),
    });
  }
  return { text: text.join("\n"), toolCalls };
}

function anthropicOutput(payload: unknown): ConversationOutput | null {
  const body = objectValue(payload);
  if (!body || !Array.isArray(body.content)) return null;
  const text: string[] = [];
  const toolCalls: ConversationToolCall[] = [];
  for (const value of body.content) {
    const block = objectValue(value);
    if (!block) continue;
    const type = stringValue(block.type);
    if (type === "text") {
      const valueText = stringValue(block.text);
      if (valueText) text.push(valueText);
      continue;
    }
    if (type === "image") {
      text.push("[Image]");
      continue;
    }
    if (type !== "tool_use" && type !== "server_tool_use") continue;
    const name = stringValue(block.name);
    if (!name) continue;
    toolCalls.push({
      id: stringValue(block.id),
      name,
      arguments: serializedObject(block.input),
    });
  }
  return { text: text.join("\n"), toolCalls };
}

function contentText(value: unknown): string {
  if (typeof value === "string") return value;
  if (!Array.isArray(value)) return "";
  return value
    .flatMap((part) => {
      if (typeof part === "string") return [part];
      const item = objectValue(part);
      if (!item) return [];
      const text =
        stringValue(item.text) ??
        stringValue(item.content) ??
        stringValue(item.refusal);
      if (text) return [text];
      const type = stringValue(item.type);
      if (type === "image" || type === "image_url" || type === "input_image") {
        return ["[Image]"];
      }
      if (type === "tool_reference") {
        const toolName = stringValue(item.toolName);
        return toolName ? [`[Tool: ${toolName}]`] : [];
      }
      return [];
    })
    .join("\n");
}

function objectValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function serializedObject(value: unknown): string | null {
  if (value === undefined || value === null) return null;
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value);
  } catch {
    return null;
  }
}

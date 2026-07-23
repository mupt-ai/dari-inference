import type { AgentMessage } from "@earendil-works/pi-agent-core";

import { getSandboxToolSpecs } from "../sandbox/tools.js";
import type { SandboxNodeState } from "../agent/types.js";
import type { JsonObject, JsonValue } from "../types.js";

export function routingRequestForNodeState(
  state: SandboxNodeState,
  options: { historyCharBudget?: number; promptCacheKey?: string } = {},
): JsonObject {
  if (options.promptCacheKey !== undefined && options.promptCacheKey.trim().length === 0) {
    throw new Error("GRPO prompt cache key must not be empty");
  }
  const messages = state.messages.map((message, index) => routingMessage(message, index));
  return {
    model: "dari/routing",
    messages: [
      { role: "system", content: state.instructions },
      ...compactRoutingHistory(messages, options.historyCharBudget),
    ],
    tools: getSandboxToolSpecs().map((tool) => ({
      type: "function",
      function: {
        name: tool.name,
        description: tool.description ?? "",
        parameters: jsonValue(tool.parametersSchema ?? { type: "object" }),
      },
    })),
    parallel_tool_calls: false,
    ...(options.promptCacheKey === undefined
      ? {}
      : { prompt_cache_key: options.promptCacheKey }),
  };
}

export function compactRoutingHistory(
  messages: JsonObject[],
  historyCharBudget: number | undefined,
): JsonObject[] {
  if (historyCharBudget === undefined || messages.length <= 1) return messages;
  if (!Number.isSafeInteger(historyCharBudget) || historyCharBudget < 512) {
    throw new Error("GRPO routing history character budget must be an integer of at least 512");
  }
  const first = messages[0] as JsonObject;
  const history = messages.slice(1);
  const totalChars = history.reduce((total, message) => total + JSON.stringify(message).length, 0);
  if (totalChars <= historyCharBudget) return messages;

  // The final marker embeds omission counts, so budget the tail against a
  // worst-case-width placeholder to keep the result within the char budget.
  const markerContent = (omittedMessages: number, omittedChars: number): string =>
    `[Router-only compaction omitted ${omittedMessages} earlier messages (~${omittedChars} chars); ` +
    "retained the task and most recent context.]";
  const markerReserve = JSON.stringify({
    role: "system",
    content: markerContent(99_999_999, 999_999_999),
  }).length;
  let remainingChars = historyCharBudget - markerReserve;
  const tail: JsonObject[] = [];
  for (let index = history.length - 1; index >= 0 && remainingChars > 0; index -= 1) {
    const message = history[index] as JsonObject;
    const serializedChars = JSON.stringify(message).length;
    if (serializedChars <= remainingChars) {
      tail.unshift(message);
      remainingChars -= serializedChars;
      continue;
    }
    const compacted = compactRoutingMessage(message, remainingChars);
    if (compacted !== undefined) tail.unshift(compacted);
    break;
  }
  // Providers reject tool results whose originating assistant tool_calls
  // message was compacted away, so the retained tail must never lead with one.
  while (tail.length > 0 && (tail[0] as JsonObject)["role"] === "tool") {
    tail.shift();
  }
  const retainedChars = tail.reduce(
    (total, message) => total + JSON.stringify(message).length,
    0,
  );
  const marker: JsonObject = {
    role: "system",
    content: markerContent(
      history.length - tail.length,
      Math.max(totalChars - retainedChars, 0),
    ),
  };
  return [first, marker, ...tail];
}

function compactRoutingMessage(message: JsonObject, maxChars: number): JsonObject | undefined {
  const content = message["content"];
  if (Array.isArray(content)) return compactRoutingMessageParts(message, content, maxChars);
  const text = contentText(content);
  const shell = { ...message, content: "" };
  // Leave room for JSON escaping introduced by the truncation marker.
  const availableChars = maxChars - JSON.stringify(shell).length - 32;
  if (availableChars < 128 || text.length === 0) return undefined;
  const compacted = { ...message, content: elideMiddle(text, availableChars) };
  return JSON.stringify(compacted).length <= maxChars ? compacted : undefined;
}

function compactRoutingMessageParts(
  message: JsonObject,
  content: JsonValue[],
  maxChars: number,
): JsonObject | undefined {
  const text = contentText(content);
  const nonTextContent = content.filter((part) => !isTextPart(part));
  const shell = { ...message, content: nonTextContent };
  const shellChars = JSON.stringify(shell).length;
  if (shellChars > maxChars) return undefined;
  if (text.length === 0) return shell;

  const availableChars = maxChars - shellChars - 32;
  if (availableChars < 128) {
    return nonTextContent.length > 0 ? shell : undefined;
  }
  const textPart: JsonObject = { type: "text", text: elideMiddle(text, availableChars) };
  const compacted = { ...message, content: compactContentParts(content, textPart) };
  if (JSON.stringify(compacted).length <= maxChars) return compacted;
  return nonTextContent.length > 0 ? shell : undefined;
}

function compactContentParts(content: JsonValue[], textPart: JsonObject): JsonValue[] {
  let insertedText = false;
  const compacted: JsonValue[] = [];
  for (const part of content) {
    if (isTextPart(part)) {
      if (!insertedText) compacted.push(textPart);
      insertedText = true;
      continue;
    }
    compacted.push(part);
  }
  if (!insertedText) compacted.push(textPart);
  return compacted;
}

function isTextPart(value: JsonValue): boolean {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    value["type"] === "text" &&
    typeof value["text"] === "string"
  );
}

function contentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.flatMap((block) => {
    if (typeof block !== "object" || block === null || Array.isArray(block)) return [];
    const text = (block as Record<string, unknown>)["text"];
    return typeof text === "string" ? [text] : [];
  }).join("\n");
}

function elideMiddle(value: string, maxChars: number): string {
  if (value.length <= maxChars) return value;
  const marker = "\n...[router history truncated]...\n";
  if (maxChars <= marker.length) return value.slice(-maxChars);
  const retainedChars = maxChars - marker.length;
  const prefixChars = Math.floor(retainedChars / 2);
  return `${value.slice(0, prefixChars)}${marker}${value.slice(-(retainedChars - prefixChars))}`;
}

function routingMessage(message: AgentMessage, index: number): JsonObject {
  if (message.role === "user") {
    return {
      role: "user",
      content: contentValue(message.content),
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
  if (message.role === "toolResult") {
    return {
      role: "tool",
      tool_call_id: message.toolCallId,
      content: contentValue(message.content),
    };
  }
  throw new Error(`Unsupported sandbox message role at index ${index}`);
}

function contentValue(value: unknown): JsonValue {
  if (typeof value === "string") return value;
  if (!Array.isArray(value)) return String(value ?? "");
  const parts: JsonValue[] = [];
  for (const block of value) {
    if (typeof block !== "object" || block === null || Array.isArray(block)) continue;
    const record = block as Record<string, unknown>;
    if (record["type"] === "text" && typeof record["text"] === "string") {
      parts.push({ type: "text", text: record["text"] });
      continue;
    }
    if (
      record["type"] === "image" &&
      typeof record["mimeType"] === "string" &&
      typeof record["data"] === "string"
    ) {
      parts.push({
        type: "image_url",
        image_url: { url: `data:${record["mimeType"]};base64,${record["data"]}` },
      });
    }
  }
  return parts;
}

function jsonValue(value: unknown): JsonValue {
  return JSON.parse(JSON.stringify(value)) as JsonValue;
}

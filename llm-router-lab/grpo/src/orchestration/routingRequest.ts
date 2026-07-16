import type { AgentMessage } from "@earendil-works/pi-agent-core";

import { getSandboxToolSpecs } from "../sandbox/tools.js";
import type { SandboxNodeState } from "../agent/types.js";
import type { JsonObject, JsonValue } from "../types.js";

export function routingRequestForNodeState(
  state: SandboxNodeState,
  options: { historyCharBudget?: number } = {},
): JsonObject {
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
  };
}

function compactRoutingHistory(messages: JsonObject[], historyCharBudget: number | undefined): JsonObject[] {
  if (historyCharBudget === undefined || messages.length <= 1) return messages;
  if (!Number.isSafeInteger(historyCharBudget) || historyCharBudget < 512) {
    throw new Error("GRPO routing history character budget must be an integer of at least 512");
  }
  const first = messages[0] as JsonObject;
  const history = messages.slice(1);
  const totalChars = history.reduce((total, message) => total + JSON.stringify(message).length, 0);
  if (totalChars <= historyCharBudget) return messages;

  const marker: JsonObject = {
    role: "system",
    content: "[Router-only compaction omitted earlier agent history; retained the task and most recent context.]",
  };
  let remainingChars = historyCharBudget - JSON.stringify(marker).length;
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
  return [first, marker, ...tail];
}

function compactRoutingMessage(message: JsonObject, maxChars: number): JsonObject | undefined {
  const text = contentText(message["content"]);
  const shell = { ...message, content: "" };
  // Leave room for JSON escaping introduced by the truncation marker.
  const availableChars = maxChars - JSON.stringify(shell).length - 32;
  if (availableChars < 128 || text.length === 0) return undefined;
  const compacted = { ...message, content: elideMiddle(text, availableChars) };
  return JSON.stringify(compacted).length <= maxChars ? compacted : undefined;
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
  return value.flatMap((block) => {
    if (typeof block !== "object" || block === null || Array.isArray(block)) return [];
    const record = block as Record<string, unknown>;
    if (record["type"] !== "text" || typeof record["text"] !== "string") return [];
    return [{ type: "text", text: record["text"] }];
  });
}

function jsonValue(value: unknown): JsonValue {
  return JSON.parse(JSON.stringify(value)) as JsonValue;
}

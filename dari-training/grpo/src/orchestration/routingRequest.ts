import type { AgentMessage } from "@earendil-works/pi-agent-core";
import { compactRoutingHistory } from "@mupt-ai/dari-router/policy-engine";

import { getSandboxToolSpecs } from "../sandbox/tools.js";
import type { SandboxNodeState } from "../agent/types.js";
import type { JsonObject, JsonValue } from "../types.js";

export { compactRoutingHistory } from "@mupt-ai/dari-router/policy-engine";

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

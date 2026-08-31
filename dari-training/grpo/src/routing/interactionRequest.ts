import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type {
  Context,
  Message,
  SimpleStreamOptions,
  Tool,
} from "@earendil-works/pi-ai/base";

import type { SandboxNodeState } from "../agent/types.js";
import { getSandboxToolSpecs } from "../sandbox/tools.js";
import type { JsonObject } from "../types.js";
import type { ProductionInteractionRequest } from "./productionRouting.js";

type InteractionItem = JsonObject;
type InteractionContent = JsonObject[];
type InteractionTool = JsonObject;

export function interactionRequestForNodeState(
  state: SandboxNodeState,
  options: { promptCacheKey?: string } = {},
): ProductionInteractionRequest {
  return interactionRequest({
    systemPrompt: state.instructions,
    messages: state.messages,
    tools: getSandboxToolSpecs().map((tool) => ({
      name: tool.name,
      description: tool.description ?? "",
      parameters: jsonObject(tool.parametersSchema ?? { type: "object" }),
    })),
    promptCacheKey: options.promptCacheKey,
  });
}

export function interactionRequestForContext(
  context: Context,
  options: SimpleStreamOptions | undefined,
): ProductionInteractionRequest {
  return interactionRequest({
    systemPrompt: context.systemPrompt || undefined,
    messages: context.messages,
    tools: context.tools ?? [],
    promptCacheKey: options?.sessionId,
    temperature: options?.temperature,
    maxOutputTokens: options?.maxTokens,
    metadata: options?.metadata,
  });
}

export function withInteractionControls(
  interaction: ProductionInteractionRequest,
  options: SimpleStreamOptions | undefined,
): ProductionInteractionRequest {
  return {
    ...interaction,
    generation: {
      ...interaction.generation,
      ...(options?.temperature === undefined ? {} : { temperature: options.temperature }),
      ...(options?.maxTokens === undefined ? {} : { maxOutputTokens: options.maxTokens }),
    },
    ...(options?.metadata === undefined ? {} : { metadata: jsonObject(options.metadata) }),
  };
}

function interactionRequest(args: {
  systemPrompt?: string | undefined;
  messages: AgentMessage[] | Message[];
  tools: Array<Pick<Tool, "name" | "description" | "parameters">>;
  promptCacheKey?: string | undefined;
  temperature?: number | undefined;
  maxOutputTokens?: number | undefined;
  metadata?: Record<string, unknown> | undefined;
}): ProductionInteractionRequest {
  if (args.promptCacheKey !== undefined && args.promptCacheKey.trim().length === 0) {
    throw new Error("GRPO prompt cache key must not be empty");
  }
  return {
    sourceProtocol: "openai_chat",
    model: "dari/routing",
    items: [
      ...(args.systemPrompt !== undefined
        ? [{
            type: "message",
            role: "system",
            content: [{ type: "text", text: args.systemPrompt }],
            contentShape: "string",
          }]
        : []),
      ...interactionItems(args.messages),
    ],
    tools: args.tools.map(interactionTool),
    parallelToolCalls: false,
    generation: {
      ...(args.temperature === undefined ? {} : { temperature: args.temperature }),
      ...(args.maxOutputTokens === undefined
        ? {}
        : { maxOutputTokens: args.maxOutputTokens }),
    },
    ...(args.promptCacheKey === undefined ? {} : { promptCacheKey: args.promptCacheKey }),
    stream: false,
    ...(args.metadata === undefined ? {} : { metadata: jsonObject(args.metadata) }),
  };
}

function interactionItems(messages: AgentMessage[] | Message[]): InteractionItem[] {
  const items: InteractionItem[] = [];
  const toolNames = new Map<string, string>();
  messages.forEach((message, index) => {
    if (message.role === "user") {
      items.push({
        type: "message",
        role: "user",
        content: interactionContent(message.content),
        contentShape: typeof message.content === "string" ? "string" : "parts",
      });
      return;
    }
    if (message.role === "assistant") {
      // Pi thinking is training-local readable text, not replayable provider
      // continuation state. Only portable assistant output enters the runtime.
      const text = message.content
        .filter((block) => block.type === "text")
        .map((block) => block.text)
        .join("");
      items.push({
        type: "message",
        role: "assistant",
        content: text.length === 0 ? [] : [{ type: "text", text }],
        contentShape: text.length === 0 ? "null" : "string",
      });
      for (const block of message.content) {
        if (block.type !== "toolCall") continue;
        toolNames.set(block.id, block.name);
        items.push({
          type: "tool_call",
          callId: block.id,
          kind: "function",
          name: block.name,
          input: JSON.stringify(block.arguments ?? {}),
        });
      }
      return;
    }
    if (message.role === "toolResult") {
      const name = toolNames.get(message.toolCallId);
      items.push({
        type: "tool_result",
        callId: message.toolCallId,
        kind: "function",
        ...(name === undefined ? {} : { name }),
        output: interactionContent(message.content),
        outputShape: "parts",
        isError: message.isError,
      });
      return;
    }
    throw new Error(`Unsupported sandbox message role at index ${index}`);
  });
  return items;
}

function interactionContent(value: unknown): InteractionContent {
  if (typeof value === "string") return [{ type: "text", text: value }];
  if (!Array.isArray(value)) return [{ type: "text", text: String(value ?? "") }];
  return value.flatMap((block): InteractionContent => {
    if (typeof block !== "object" || block === null || Array.isArray(block)) return [];
    const record = block as Record<string, unknown>;
    if (record["type"] === "text" && typeof record["text"] === "string") {
      return [{ type: "text", text: record["text"] }];
    }
    if (
      record["type"] === "image" &&
      typeof record["mimeType"] === "string" &&
      typeof record["data"] === "string"
    ) {
      return [{
        type: "image",
        url: `data:${record["mimeType"]};base64,${record["data"]}`,
      }];
    }
    return [];
  });
}

function interactionTool(
  tool: Pick<Tool, "name" | "description" | "parameters">,
): InteractionTool {
  return {
    kind: "function",
    name: tool.name,
    description: tool.description ?? "",
    parameters: jsonObject(tool.parameters),
  };
}

function jsonObject(value: unknown): JsonObject {
  const parsed: unknown = JSON.parse(JSON.stringify(value));
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("Expected a JSON object");
  }
  return parsed as JsonObject;
}

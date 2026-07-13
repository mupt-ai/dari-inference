import { HttpError } from "../http/errors";
import type {
  InteractionContent,
  InteractionItem,
  InteractionRequest,
  InteractionTool,
  ProviderContinuationState,
  ProviderIdentity,
} from "../interaction/types";
import { parseDataImageUrl } from "../interaction/image";
import { toolWireName } from "../interaction/tool_identity";
import {
  compatibleProviderContinuation,
  sameProviderIdentity,
} from "../interaction/provider_continuation_state";
import { isRecord } from "../types";

const UNKNOWN_SOURCE: ProviderIdentity = {
  provider: "dari",
  api: "interaction-history",
  model: "unknown",
};

type PiAssistant = {
  role: "assistant";
  content: Array<Record<string, unknown>>;
  api: string;
  provider: string;
  model: string;
  usage: Record<string, unknown>;
  stopReason: "stop" | "toolUse";
  timestamp: number;
};

export function buildContext(request: InteractionRequest, target: ProviderIdentity): Record<string, unknown> {
  const systemParts: string[] = request.instructions ? [request.instructions] : [];
  const messages: Array<Record<string, unknown>> = [];
  const toolCalls = new Map<string, { id: string; name: string }>();
  const timestamp = Date.now();
  let pending: PiAssistant | null = null;

  const flushAssistant = () => {
    if (!pending) return;
    if (pending.content.length === 0) pending.content.push({ type: "text", text: "" });
    pending.stopReason = pending.content.some((part) => part.type === "toolCall") ? "toolUse" : "stop";
    messages.push(pending);
    pending = null;
  };
  const assistantFor = (source: ProviderIdentity): PiAssistant => {
    if (pending && !sameProviderIdentity(pending, source)) flushAssistant();
    pending ??= {
      role: "assistant",
      content: [],
      ...source,
      usage: zeroUsage(),
      stopReason: "stop",
      timestamp,
    };
    return pending;
  };
  const assistantForReasoning = (source: ProviderIdentity): PiAssistant => {
    // Codex can persist a streamed tool call before reasoning recovered from
    // the terminal response. Both items still belong to one assistant turn.
    if (pending && sameProviderIdentity(pending, UNKNOWN_SOURCE)) {
      pending.provider = source.provider;
      pending.api = source.api;
      pending.model = source.model;
    }
    return assistantFor(source);
  };
  for (const [itemIndex, item] of request.items.entries()) {
    if (item.type === "message" && (item.role === "system" || item.role === "developer")) {
      flushAssistant();
      const text = readableContent(item.content);
      if (text) systemParts.push(text);
      continue;
    }
    if (item.type === "message" && item.role === "user") {
      flushAssistant();
      messages.push({ role: "user", content: userContent(item.content, item.contentShape), timestamp });
      continue;
    }
    if (item.type === "tool_result") {
      flushAssistant();
      const call = toolCalls.get(item.callId);
      messages.push({
        role: "toolResult",
        toolCallId: call?.id ?? item.callId,
        toolName: call?.name ?? item.name ?? "tool",
        content: toolResultContent(item.output),
        isError: false,
        timestamp,
      });
      continue;
    }
    if (item.type === "reasoning") {
      const continuation = compatibleProviderContinuation(item.continuation, target);
      if (continuation) {
        const assistant = assistantForReasoning(continuation.source);
        const firstNonReasoning = assistant.content.findIndex((content) => content.type !== "thinking");
        assistant.content.splice(
          firstNonReasoning === -1 ? assistant.content.length : firstNonReasoning,
          0,
          thinkingContent(item, continuation)
        );
      } else {
        const readable = [...item.summary, ...item.content].join("\n");
        if (readable) {
          const assistant = assistantForReasoning(item.source ?? item.continuation?.source ?? UNKNOWN_SOURCE);
          const firstToolCall = assistant.content.findIndex((content) => content.type === "toolCall");
          assistant.content.splice(firstToolCall === -1 ? assistant.content.length : firstToolCall, 0, {
            type: "text",
            text: readable,
          });
        }
      }
      continue;
    }
    if (item.type === "tool_call") {
      const assistant = assistantFor(pending ? identityOf(pending) : UNKNOWN_SOURCE);
      const id = piToolCallId(item.callId, item.id, target);
      const name = toolWireName(item.namespace, item.name);
      assistant.content.push({
        type: "toolCall",
        id,
        name,
        arguments: toolArguments(item.kind, item.input),
      });
      toolCalls.set(item.callId, { id, name });
      continue;
    }
    if (item.role === "assistant") {
      const assistant = assistantFor(item.source ?? (pending ? identityOf(pending) : UNKNOWN_SOURCE));
      for (const [contentIndex, content] of item.content.entries()) {
        if (content.type === "text") {
          const signatureId = item.id ?? (item.phase ? `msg_dari_${itemIndex}_${contentIndex}` : undefined);
          assistant.content.push({
            type: "text",
            text: content.text,
            ...(signatureId ? { textSignature: textSignature(signatureId, item.phase) } : {}),
          });
        } else {
          assistant.content.push({ type: "text", text: "(assistant image omitted)" });
        }
      }
    }
  }
  flushAssistant();

  const context: Record<string, unknown> = { messages };
  if (systemParts.length > 0) context.systemPrompt = systemParts.join("\n\n");
  if (request.tools.length > 0) context.tools = request.tools.map(toolToPi);
  return context;
}

function thinkingContent(
  item: Extract<InteractionItem, { type: "reasoning" }>,
  continuation: ProviderContinuationState
): Record<string, unknown> {
  if (continuation.kind === "openai_reasoning") {
    const providerItemId = continuation.providerItemId ?? item.id;
    return {
      type: "thinking",
      thinking: [...item.summary, ...item.content].join("\n"),
      thinkingSignature: JSON.stringify({
        type: "reasoning",
        ...(providerItemId ? { id: providerItemId } : {}),
        summary: item.summary.map((text) => ({ type: "summary_text", text })),
        ...(item.content.length
          ? { content: item.content.map((text) => ({ type: "reasoning_text", text })) }
          : {}),
        encrypted_content: continuation.encryptedContent,
      }),
    };
  }
  if (continuation.kind === "anthropic_thinking") {
    return {
      type: "thinking",
      thinking: continuation.thinking,
      thinkingSignature: continuation.signature,
    };
  }
  return {
    type: "thinking",
    thinking: "",
    thinkingSignature: continuation.data,
    redacted: true,
  };
}

function userContent(
  content: InteractionContent[],
  shape: "string" | "parts" | "null" | "absent"
): string | Array<Record<string, unknown>> {
  if (shape !== "parts") return content.filter((part) => part.type === "text").map((part) => part.text).join("");
  return content.map(contentToPi);
}

function toolResultContent(content: string | InteractionContent[] | null): Array<Record<string, unknown>> {
  if (content === null) return [];
  if (typeof content === "string") return [{ type: "text", text: content }];
  return content.map(contentToPi);
}

function contentToPi(content: InteractionContent): Record<string, unknown> {
  if (content.type === "text") return { type: "text", text: content.text };
  const image = parseDataImageUrl(content.url);
  if (!image) {
    throw new HttpError(400, "Only base64 data URLs are supported for routed image input.", "invalid_request_error", "input.image_url");
  }
  return { type: "image", mimeType: image.mimeType, data: image.data };
}

function readableContent(content: InteractionContent[]): string {
  return content.map((part) => (part.type === "text" ? part.text : "(image omitted)")).join("\n");
}

function toolToPi(tool: InteractionTool): Record<string, unknown> {
  return {
    name: toolWireName(tool.namespace, tool.name),
    description: tool.description ?? "",
    parameters:
      tool.kind === "function"
        ? tool.parameters ?? { type: "object", properties: {} }
        : {
            type: "object",
            properties: { input: { type: "string" } },
            required: ["input"],
            additionalProperties: false,
          },
  };
}

function toolArguments(kind: "function" | "custom", input: string | Record<string, unknown> | undefined): Record<string, unknown> {
  if (kind === "custom") return { input: typeof input === "string" ? input : "" };
  if (input && typeof input === "object") return input;
  if (typeof input !== "string" || input.trim() === "") return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(input);
  } catch {
    throw new HttpError(400, "Function tool arguments must contain a JSON object.", "invalid_request_error", "input.arguments");
  }
  if (!isRecord(parsed)) {
    throw new HttpError(400, "Function tool arguments must contain a JSON object.", "invalid_request_error", "input.arguments");
  }
  return parsed;
}

function piToolCallId(callId: string, itemId: string | undefined, target: ProviderIdentity): string {
  return itemId && (target.api === "openai-responses" || target.api === "azure-openai-responses")
    ? `${callId}|${itemId}`
    : callId;
}

function textSignature(id: string, phase: "commentary" | "final_answer" | undefined): string {
  return JSON.stringify({ v: 1, id, ...(phase ? { phase } : {}) });
}

function identityOf(value: Pick<PiAssistant, "provider" | "api" | "model">): ProviderIdentity {
  return { provider: value.provider, api: value.api, model: value.model };
}

function zeroUsage(): Record<string, unknown> {
  return {
    input: 0,
    output: 0,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
}

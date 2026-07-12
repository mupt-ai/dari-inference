import { HttpError } from "../http/errors";
import { isRecord } from "../types";
import type {
  InteractionItem,
  InteractionOutput,
  InteractionRequest,
  InteractionTool,
  InteractionUsage,
  ProviderContinuationState,
  ProviderIdentity,
  ToolKind,
} from "./types";

export function piMessageToInteractionOutput(
  message: Record<string, unknown>,
  source: ProviderIdentity,
  request: Pick<InteractionRequest, "tools">
): InteractionOutput {
  const tools = toolDefinitions(request.tools);
  const items: InteractionOutput["items"] = [];
  const content = message.content;
  if (content !== undefined && !Array.isArray(content)) throw invalidProviderOutput("content must be an array.");

  for (const block of content ?? []) {
    if (!isRecord(block)) throw invalidProviderOutput("content blocks must be objects.");
    if (block.type === "text") {
      if (typeof block.text !== "string") throw invalidProviderOutput("text content is missing text.");
      const signature = textSignature(block.textSignature);
      items.push({
        type: "message",
        ...(signature?.id ? { id: signature.id } : {}),
        role: "assistant",
        content: [{ type: "text", text: block.text }],
        contentShape: "parts",
        ...(signature?.phase ? { phase: signature.phase } : {}),
        source,
      });
      continue;
    }
    if (block.type === "thinking") {
      items.push(reasoningItem(block, source));
      continue;
    }
    if (block.type === "toolCall") {
      items.push(toolCallItem(block, source, tools));
      continue;
    }
    throw invalidProviderOutput(`content block type '${String(block.type ?? "unknown")}' is not supported.`);
  }

  return {
    responseId: optionalString(message.responseId),
    createdAtMs: finiteNumber(message.timestamp) ?? Date.now(),
    source,
    items,
    usage: interactionUsage(message.usage),
    stopReason: stopReason(message.stopReason),
    ...(typeof message.errorMessage === "string" ? { errorMessage: message.errorMessage } : {}),
  };
}

function reasoningItem(
  block: Record<string, unknown>,
  source: ProviderIdentity
): Extract<InteractionItem, { type: "reasoning" }> {
  const thinking = typeof block.thinking === "string" ? block.thinking : "";
  const signature = optionalString(block.thinkingSignature);
  if (source.api === "openai-responses" || source.api === "azure-openai-responses") {
    const native = signature ? openAIReasoningItem(signature) : null;
    return {
      type: "reasoning",
      ...(native?.id ? { id: native.id } : {}),
      summary: native?.summary ?? (thinking ? [thinking] : []),
      content: native?.content ?? [],
      source,
      ...(native?.encryptedContent
        ? {
            continuation: {
              kind: "openai_reasoning",
              source,
              encryptedContent: native.encryptedContent,
            },
          }
        : {}),
    };
  }
  if (source.api === "anthropic-messages" && signature) {
    const continuation: ProviderContinuationState = block.redacted === true
      ? { kind: "anthropic_redacted_thinking", source, data: signature }
      : { kind: "anthropic_thinking", source, thinking, signature };
    return {
      type: "reasoning",
      summary: block.redacted === true || !thinking ? [] : [thinking],
      content: [],
      source,
      continuation,
    };
  }
  return {
    type: "reasoning",
    summary: thinking ? [thinking] : [],
    content: [],
    source,
  };
}

function toolCallItem(
  block: Record<string, unknown>,
  source: ProviderIdentity,
  tools: Map<string, InteractionTool>
): Extract<InteractionItem, { type: "tool_call" }> {
  const piId = requiredString(block.id, "tool call ID");
  const flattenedName = requiredString(block.name, "tool call name");
  const identity = toolCallIdentity(piId, source);
  const tool = tools.get(flattenedName);
  const kind: ToolKind = tool?.kind ?? "function";
  const argumentsValue = isRecord(block.arguments) ? block.arguments : {};
  return {
    type: "tool_call",
    ...(identity.itemId ? { id: identity.itemId } : {}),
    callId: identity.callId,
    kind,
    name: tool?.name ?? flattenedName,
    ...(tool?.namespace ? { namespace: tool.namespace } : {}),
    input: kind === "custom" ? customInput(argumentsValue) : argumentsValue,
    execution: tool?.execution ?? "harness",
    status: "completed",
  };
}

function toolCallIdentity(id: string, source: ProviderIdentity): { callId: string; itemId?: string } {
  if (source.api !== "openai-responses" && source.api !== "azure-openai-responses") return { callId: id };
  const separator = id.indexOf("|");
  if (separator <= 0 || separator === id.length - 1) return { callId: id };
  return { callId: id.slice(0, separator), itemId: id.slice(separator + 1) };
}

function toolDefinitions(tools: InteractionTool[]): Map<string, InteractionTool> {
  return new Map(tools.map((tool) => [flattenToolName(tool.namespace, tool.name), tool]));
}

function customInput(value: Record<string, unknown>): string {
  return typeof value.input === "string" ? value.input : "";
}

function openAIReasoningItem(value: string): {
  id?: string;
  summary: string[];
  content: string[];
  encryptedContent?: string;
} | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    return null;
  }
  if (!isRecord(parsed) || parsed.type !== "reasoning") return null;
  return {
    id: optionalString(parsed.id),
    summary: reasoningText(parsed.summary, "summary_text"),
    content: reasoningText(parsed.content, "reasoning_text"),
    encryptedContent: optionalString(parsed.encrypted_content),
  };
}

function reasoningText(value: unknown, type: "summary_text" | "reasoning_text"): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry) =>
    isRecord(entry) && entry.type === type && typeof entry.text === "string" ? [entry.text] : []
  );
}

function textSignature(value: unknown): { id?: string; phase?: "commentary" | "final_answer" } | null {
  if (typeof value !== "string" || !value) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    if (!isRecord(parsed) || parsed.v !== 1) return { id: value };
    const phase = parsed.phase === "commentary" || parsed.phase === "final_answer" ? parsed.phase : undefined;
    return { id: optionalString(parsed.id), ...(phase ? { phase } : {}) };
  } catch {
    return { id: value };
  }
}

function interactionUsage(value: unknown): InteractionUsage {
  const usage = isRecord(value) ? value : {};
  const cost = isRecord(usage.cost) ? usage.cost : {};
  const input = finiteNumber(usage.input) ?? 0;
  const output = finiteNumber(usage.output) ?? 0;
  const cacheRead = finiteNumber(usage.cacheRead) ?? 0;
  const cacheWrite = finiteNumber(usage.cacheWrite) ?? 0;
  const inputCost = finiteNumber(cost.input) ?? 0;
  const outputCost = finiteNumber(cost.output) ?? 0;
  const cacheReadCost = finiteNumber(cost.cacheRead) ?? 0;
  const cacheWriteCost = finiteNumber(cost.cacheWrite) ?? 0;
  return {
    input,
    output,
    cacheRead,
    cacheWrite,
    totalTokens: finiteNumber(usage.totalTokens) ?? input + output + cacheRead + cacheWrite,
    cost: {
      input: inputCost,
      output: outputCost,
      cacheRead: cacheReadCost,
      cacheWrite: cacheWriteCost,
      total: finiteNumber(cost.total) ?? inputCost + outputCost + cacheReadCost + cacheWriteCost,
    },
  };
}

function stopReason(value: unknown): InteractionOutput["stopReason"] {
  if (value === "length") return "length";
  if (value === "toolUse") return "tool_use";
  if (value === "error") return "error";
  if (value === "aborted") return "aborted";
  return "stop";
}

function flattenToolName(namespace: string | undefined, name: string): string {
  return namespace ? `${namespace}__${name}` : name;
}

function requiredString(value: unknown, field: string): string {
  if (typeof value !== "string" || !value) throw invalidProviderOutput(`${field} is missing.`);
  return value;
}

function optionalString(value: unknown): string | undefined {
  return typeof value === "string" && value ? value : undefined;
}

function finiteNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function invalidProviderOutput(message: string): HttpError {
  return new HttpError(502, `Provider output ${message}`, "provider_output_invalid");
}

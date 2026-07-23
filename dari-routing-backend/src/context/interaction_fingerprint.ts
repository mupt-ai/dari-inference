import { createHash } from "node:crypto";

import {
  canonicalMessage,
  headHash,
  optionsFingerprints,
  stableStringify,
  type ChatCompletionRequest,
  type ChatMessage,
} from "@dari/router-core";

import { appendChatText, interactionToChatCompletions } from "../protocol/output/chat_completions_request";
import { chatHostedToolReplayPayload } from "../protocol/output/chat_completions";
import { compatibleProviderContinuation } from "../interaction/provider_continuation_state";
import type {
  InteractionContent,
  InteractionItem,
  InteractionOutput,
  InteractionRequest,
  ProviderContinuationState,
  ProviderIdentity,
} from "../interaction/types";
import { providerToolCallId, toolWireName } from "../interaction/tool_identity";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";

const MAX_CONTINUATION_TARGETS = 16;

type FingerprintMessage = ChatMessage & {
  item_index?: number;
  item_id?: string;
  phase?: "commentary" | "final_answer";
  reasoning_items?: ReasoningFingerprint[];
};

type ReasoningFingerprint = {
  item_id?: string;
  readable_sha256: string;
  continuation_state_sha256?: string;
};

type MessageFingerprintPolicy = {
  includeItemIds: boolean;
  includePhase: boolean;
  canonicalizeFunctionArguments: boolean;
};

export type InteractionPrefixContext = {
  chainByModel: ReadonlyMap<string, string[]>;
  itemIndexByHashByModel: ReadonlyMap<string, ReadonlyMap<string, number>>;
  targetByModel: ReadonlyMap<string, ProviderIdentity>;
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
};

/**
 * Hash variants sent during router resolution. The portable chain covers
 * providers that receive readable history only. Exact continuation-source
 * variants cover a return to the originating model. Because provider APIs
 * are unknown before resolution, Responses tool history also contributes a
 * composite call/item-ID variant for OpenAI-compatible Responses targets.
 */
export function interactionPrefixLookupHashes(routerId: string, request: InteractionRequest): string[] {
  const targets: Array<ProviderIdentity | null> = [null];
  const seen = new Set<string>();

  for (let index = request.items.length - 1; index >= 0 && seen.size < MAX_CONTINUATION_TARGETS; index -= 1) {
    const item = request.items[index];
    if (item.type !== "reasoning" || !item.continuation) continue;
    const key = identityKey(item.continuation.source);
    if (seen.has(key)) continue;
    seen.add(key);
    targets.push(item.continuation.source);
  }

  const chains = targets.map((target) => interactionPrefixChain(routerId, request, target));
  if (request.sourceProtocol === "openai_responses") {
    chains.push(interactionPrefixChainFor(routerId, request, null, "openai-responses"));
  }
  return deepestDistinctHashes(chains, ROUTING_PREFIX_HASHES_MAX_COUNT);
}

export function interactionPrefixContext(
  routerId: string,
  request: InteractionRequest,
  targets: ReadonlyMap<string, ProviderIdentity>
): InteractionPrefixContext {
  const chainByModel = new Map<string, string[]>();
  const itemIndexByHashByModel = new Map<string, ReadonlyMap<string, number>>();
  for (const [model, target] of targets) {
    const steps = interactionPrefixStepsFor(routerId, request, target, target.api);
    chainByModel.set(model, steps.map((step) => step.hash));
    itemIndexByHashByModel.set(
      model,
      new Map(steps.map((step) => [step.hash, step.itemIndex])),
    );
  }
  return {
    chainByModel,
    itemIndexByHashByModel,
    targetByModel: targets,
    fingerprints: optionsFingerprints(interactionToChatCompletions(request)),
  };
}

export function interactionPrefixChain(
  routerId: string,
  request: InteractionRequest,
  target: ProviderIdentity | null
): string[] {
  return interactionPrefixStepsFor(routerId, request, target, target?.api ?? null)
    .map((step) => step.hash);
}

function interactionPrefixChainFor(
  routerId: string,
  request: InteractionRequest,
  target: ProviderIdentity | null,
  toolCallApi: string | null
): string[] {
  return interactionPrefixStepsFor(routerId, request, target, toolCallApi)
    .map((step) => step.hash);
}

function interactionPrefixStepsFor(
  routerId: string,
  request: InteractionRequest,
  target: ProviderIdentity | null,
  toolCallApi: string | null,
): Array<{ hash: string; itemIndex: number }> {
  const chat = interactionToChatCompletions(request);
  let hash = headHash(routerId, providerVisibleHeadRequest(request, chat));
  const steps: Array<{ hash: string; itemIndex: number }> = [];
  const responses = request.sourceProtocol === "openai_responses";
  const messages = request.sourceProtocol === "openai_chat"
    ? fingerprintChatInputMessages(request.items, target, toolCallApi)
    : fingerprintMessages(request.items, target, toolCallApi, {
        includeItemIds: true,
        includePhase: responses,
        canonicalizeFunctionArguments: responses,
      });
  for (const message of messages) {
    if (message.role === "system" || message.role === "developer") continue;
    hash = extendFingerprintHash(hash, message);
    steps.push({
      hash,
      itemIndex: message.item_index ?? Math.max(0, request.items.length - 1),
    });
  }
  return steps;
}

function providerVisibleHeadRequest(
  request: InteractionRequest,
  chat: ChatCompletionRequest,
): ChatCompletionRequest {
  const systemParts = request.instructions ? [request.instructions] : [];
  for (const item of request.items) {
    if (item.type !== "message" || (item.role !== "system" && item.role !== "developer")) continue;
    const text = item.content
      .map((part) => (part.type === "text" ? part.text : "(image omitted)"))
      .join("\n");
    if (text) systemParts.push(text);
  }
  return {
    ...chat,
    messages: systemParts.length > 0
      ? [{ role: "system", content: systemParts.join("\n\n") }]
      : [],
  };
}

export function extendInteractionChain(
  lastHash: string,
  output: InteractionOutput,
  target: ProviderIdentity,
  policy: {
    includeItemIds: boolean;
    sourceProtocol: InteractionRequest["sourceProtocol"];
  }
): string[] {
  let hash = lastHash;
  const extension: string[] = [];
  const messages = policy.sourceProtocol === "openai_chat"
    ? [fingerprintChatOutputMessage(output.items, target)]
    : fingerprintMessages(output.items, target, target.api, {
        includeItemIds: policy.includeItemIds,
        includePhase: policy.sourceProtocol === "openai_responses",
        canonicalizeFunctionArguments: true,
      });
  for (const message of messages) {
    if (message.role === "system" || message.role === "developer") continue;
    hash = extendFingerprintHash(hash, message);
    extension.push(hash);
  }
  return extension;
}

// Chat carries reasoning, assistant text, and tool calls in one assistant
// message. Its canonical interaction items intentionally separate those
// concerns, so prefix hashing must regroup one wire message before hashing.
// This keeps the stored output extension byte-identical to the next Chat
// request after the client echoes the response.
function fingerprintChatInputMessages(
  items: ReadonlyArray<InteractionItem>,
  target: ProviderIdentity | null,
  toolCallApi: string | null,
): FingerprintMessage[] {
  const messages: FingerprintMessage[] = [];
  const toolCalls = new Map<string, string>();
  let pendingReasoning: ReasoningFingerprint[] = [];
  let pendingReasoningItemIndex = -1;

  const flushReasoning = () => {
    if (pendingReasoning.length === 0) return;
    messages.push({
      role: "assistant",
      item_index: pendingReasoningItemIndex,
      content: null,
      reasoning_items: pendingReasoning,
    });
    pendingReasoning = [];
    pendingReasoningItemIndex = -1;
  };

  for (const [itemIndex, item] of items.entries()) {
    if (item.type === "reasoning") {
      pendingReasoning.push(reasoningFingerprint(item, target, false));
      pendingReasoningItemIndex = itemIndex;
      continue;
    }
    if (item.type === "message") {
      if (item.role !== "assistant") flushReasoning();
      messages.push({
        role: item.role,
        item_index: itemIndex,
        ...contentField(item.content, item.contentShape),
        ...(item.role === "assistant" && pendingReasoning.length > 0
          ? { reasoning_items: pendingReasoning }
          : {}),
      });
      pendingReasoning = [];
      pendingReasoningItemIndex = -1;
      continue;
    }
    if (item.type === "tool_result") {
      flushReasoning();
      messages.push({
        role: "tool",
        item_index: itemIndex,
        tool_call_id: toolCalls.get(item.callId) ?? item.callId,
        ...contentField(item.output, item.outputShape),
      });
      continue;
    }

    flushReasoning();
    let assistant = messages.at(-1);
    if (!assistant || assistant.role !== "assistant") {
      assistant = { role: "assistant", content: null, item_index: itemIndex };
      messages.push(assistant);
    }
    assistant.item_index = itemIndex;
    if (item.type === "tool_call") {
      const id = appendToolCall(assistant, item, toolCallApi, false, false);
      toolCalls.set(item.callId, id);
    } else {
      appendHostedToolCall(assistant, item);
    }
  }
  flushReasoning();
  return messages;
}

function fingerprintChatOutputMessage(
  items: ReadonlyArray<InteractionItem>,
  target: ProviderIdentity,
): FingerprintMessage {
  const assistant: FingerprintMessage = { role: "assistant", content: "" };
  const textParts: string[] = [];

  for (const item of items) {
    if (item.type === "reasoning") {
      assistant.reasoning_items = [
        ...(assistant.reasoning_items ?? []),
        reasoningFingerprint(item, target, false),
      ];
      continue;
    }
    if (item.type === "message") {
      if (typeof item.content === "string") {
        textParts.push(item.content);
      } else if (Array.isArray(item.content)) {
        textParts.push(
          ...item.content
            .filter((part): part is { type: "text"; text: string } => part.type === "text")
            .map((part) => part.text),
        );
      }
      continue;
    }
    if (item.type === "tool_call") {
      const name = toolWireName(item.namespace, item.name);
      assistant.tool_calls = [
        ...(assistant.tool_calls ?? []),
        {
          id: item.callId,
          type: item.kind,
          function: {
            name,
            arguments:
              typeof item.input === "string"
                ? item.input
                : JSON.stringify(item.input ?? {}),
          },
        },
      ];
      continue;
    }
    if (item.type === "hosted_tool_call") appendHostedToolCall(assistant, item);
  }

  assistant.content = assistant.tool_calls?.length && textParts.length === 0
    ? null
    : textParts.join("");
  return assistant;
}

function fingerprintMessages(
  items: ReadonlyArray<InteractionItem>,
  target: ProviderIdentity | null,
  toolCallApi: string | null,
  policy: MessageFingerprintPolicy
): FingerprintMessage[] {
  const messages: FingerprintMessage[] = [];
  const toolCalls = new Map<string, string>();

  for (const [itemIndex, item] of items.entries()) {
    if (item.type === "reasoning") {
      const continuation = compatibleProviderContinuation(item.continuation, target);
      const readable = continuationReadableText(item, continuation);
      const itemFingerprint = reasoningFingerprint(item, target, policy.includeItemIds);
      const previous = messages.at(-1);
      if (
        previous?.role === "assistant"
        && (previous.tool_calls?.length || previous.reasoning_items?.length)
      ) {
        previous.item_index = itemIndex;
        previous.content = appendChatText(previous.content, readable);
        previous.reasoning_items = [...(previous.reasoning_items ?? []), itemFingerprint];
        continue;
      }
      messages.push({
        role: "assistant",
        item_index: itemIndex,
        content: readable || null,
        reasoning_items: [itemFingerprint],
      });
      continue;
    }
    if (item.type === "tool_result") {
      messages.push({
        role: "tool",
        item_index: itemIndex,
        tool_call_id: toolCalls.get(item.callId) ?? item.callId,
        ...contentField(item.output, item.outputShape),
      });
      continue;
    }
    if (item.type === "tool_call") {
      let assistant = messages.at(-1);
      if (!assistant || assistant.role !== "assistant") {
        assistant = { role: "assistant", content: null, item_index: itemIndex };
        messages.push(assistant);
      }
      assistant.item_index = itemIndex;
      const id = appendToolCall(
        assistant,
        item,
        toolCallApi,
        policy.includeItemIds,
        policy.canonicalizeFunctionArguments,
      );
      toolCalls.set(item.callId, id);
      continue;
    }
    if (item.type === "hosted_tool_call") {
      let assistant = messages.at(-1);
      if (!assistant || assistant.role !== "assistant") {
        assistant = { role: "assistant", content: null, item_index: itemIndex };
        messages.push(assistant);
      }
      assistant.item_index = itemIndex;
      appendHostedToolCall(assistant, item);
      continue;
    }
    messages.push({
      role: item.role,
      item_index: itemIndex,
      ...contentField(item.content, item.contentShape),
      ...(policy.includeItemIds && item.id ? { item_id: item.id } : {}),
      ...(policy.includePhase && item.phase ? { phase: item.phase } : {}),
    });
  }
  return messages;
}

function reasoningFingerprint(
  item: Extract<InteractionItem, { type: "reasoning" }>,
  target: ProviderIdentity | null,
  includeItemId: boolean,
): ReasoningFingerprint {
  const continuation = compatibleProviderContinuation(item.continuation, target);
  const readable = continuationReadableText(item, continuation);
  return {
    ...(includeItemId && item.id ? { item_id: item.id } : {}),
    readable_sha256: sha256(readable),
    ...(continuation
      ? { continuation_state_sha256: sha256(stableStringify(continuation)) }
      : {}),
  };
}

function appendToolCall(
  assistant: FingerprintMessage,
  item: Extract<InteractionItem, { type: "tool_call" }>,
  toolCallApi: string | null,
  includeItemId: boolean,
  canonicalizeFunctionArguments: boolean,
): string {
  const id = providerToolCallId(
    item.callId,
    includeItemId ? item.id : undefined,
    toolCallApi,
  );
  assistant.tool_calls = [
    ...(assistant.tool_calls ?? []),
    {
      id,
      type: item.kind,
      function: {
        name: toolWireName(item.namespace, item.name),
        arguments: toolArguments(item.kind, item.input, canonicalizeFunctionArguments),
      },
    },
  ];
  return id;
}

function appendHostedToolCall(
  assistant: FingerprintMessage,
  item: Extract<InteractionItem, { type: "hosted_tool_call" }>,
): void {
  assistant.tool_calls = [
    ...(assistant.tool_calls ?? []),
    {
      id: item.id,
      type: "hosted",
      function: {
        name: item.tool,
        arguments: stableStringify(chatHostedToolReplayPayload(item)),
      },
    },
  ];
}

function continuationReadableText(
  item: Extract<InteractionItem, { type: "reasoning" }>,
  continuation: ProviderContinuationState | null
): string {
  if (continuation?.kind === "anthropic_thinking") return continuation.thinking;
  if (continuation?.kind === "anthropic_redacted_thinking") return "";
  return [...item.summary, ...item.content].join("\n");
}

function canonicalFingerprintMessage(message: FingerprintMessage): string {
  if (!message.item_id && !message.phase && !message.reasoning_items) {
    return canonicalMessage(message);
  }
  const base = JSON.parse(canonicalMessage(message)) as Record<string, unknown>;
  return stableStringify({
    ...base,
    ...(message.item_id ? { item_id: message.item_id } : {}),
    ...(message.phase ? { phase: message.phase } : {}),
    ...(message.reasoning_items ? { reasoning_items: message.reasoning_items } : {}),
  });
}

function extendFingerprintHash(lastHash: string, message: FingerprintMessage): string {
  return sha256(`${lastHash}\u0000${canonicalFingerprintMessage(message)}`);
}

function toolArguments(
  kind: "function" | "custom",
  input: string | Record<string, unknown> | undefined,
  canonicalizeFunctionArguments: boolean
): unknown {
  if (kind === "custom") return JSON.stringify({ input: typeof input === "string" ? input : "" });
  if (canonicalizeFunctionArguments && typeof input === "string") {
    try {
      const parsed: unknown = JSON.parse(input);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
    } catch {
      // Provider execution reports malformed function arguments separately;
      // fingerprinting itself must remain best-effort.
    }
  }
  return input;
}

function contentField(
  content: string | InteractionContent[] | null,
  shape: "string" | "parts" | "null" | "absent"
): Pick<ChatMessage, "content"> {
  if (shape === "absent") return {};
  if (shape === "null") return { content: null };
  if (shape === "string") {
    if (typeof content === "string") return { content };
    if (!Array.isArray(content)) return { content: "" };
    return {
      content: content
        .filter((part): part is { type: "text"; text: string } =>
          typeof part === "object" && part !== null && "type" in part && part.type === "text"
        )
        .map((part) => part.text)
        .join(""),
    };
  }
  if (!Array.isArray(content)) return { content: [] };
  return {
    content: content.map((part) =>
      part.type === "text"
        ? { type: "text", text: part.text }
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

function deepestDistinctHashes(chains: string[][], max: number): string[] {
  const result: string[] = [];
  const seen = new Set<string>();
  for (let depth = 1; result.length < max; depth += 1) {
    let found = false;
    for (const chain of chains) {
      const hash = chain.at(-depth);
      if (!hash) continue;
      found = true;
      if (!seen.has(hash)) {
        seen.add(hash);
        result.push(hash);
        if (result.length === max) break;
      }
    }
    if (!found) break;
  }
  return result;
}

function identityKey(identity: ProviderIdentity): string {
  return `${identity.provider}\u0000${identity.api}\u0000${identity.model}`;
}

function sha256(text: string): string {
  return createHash("sha256").update(text, "utf8").digest("hex");
}

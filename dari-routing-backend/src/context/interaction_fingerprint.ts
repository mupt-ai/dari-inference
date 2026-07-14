import { createHash } from "node:crypto";

import { appendChatText, interactionToChatCompletions } from "../interaction/chat_completions";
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
import type { ChatMessage } from "../types";
import {
  canonicalMessage,
  headHash,
  optionsFingerprints,
  stableStringify,
} from "./fingerprint";

const MAX_CONTINUATION_TARGETS = 16;

type FingerprintMessage = ChatMessage & {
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
  canonicalizeFunctionArguments: boolean;
};

export type InteractionPrefixContext = {
  chainByModel: ReadonlyMap<string, string[]>;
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
  for (const [model, target] of targets) {
    chainByModel.set(model, interactionPrefixChain(routerId, request, target));
  }
  return {
    chainByModel,
    targetByModel: targets,
    fingerprints: optionsFingerprints(interactionToChatCompletions(request)),
  };
}

export function interactionPrefixChain(
  routerId: string,
  request: InteractionRequest,
  target: ProviderIdentity | null
): string[] {
  return interactionPrefixChainFor(routerId, request, target, target?.api ?? null);
}

function interactionPrefixChainFor(
  routerId: string,
  request: InteractionRequest,
  target: ProviderIdentity | null,
  toolCallApi: string | null
): string[] {
  const chat = interactionToChatCompletions(request);
  let hash = headHash(routerId, chat);
  const chain: string[] = [];
  const responses = request.sourceProtocol === "openai_responses";
  const messages = fingerprintMessages(request.items, target, toolCallApi, {
    includeItemIds: true,
    canonicalizeFunctionArguments: responses,
  });
  for (const message of messages) {
    if (message.role === "system" || message.role === "developer") continue;
    hash = extendFingerprintHash(hash, message);
    chain.push(hash);
  }
  return chain;
}

export function extendInteractionChain(
  lastHash: string,
  output: InteractionOutput,
  target: ProviderIdentity,
  includeItemIds: boolean
): string[] {
  let hash = lastHash;
  const extension: string[] = [];
  const messages = fingerprintMessages(output.items, target, target.api, {
    includeItemIds,
    canonicalizeFunctionArguments: true,
  });
  for (const message of messages) {
    if (message.role === "system" || message.role === "developer") continue;
    hash = extendFingerprintHash(hash, message);
    extension.push(hash);
  }
  return extension;
}

function fingerprintMessages(
  items: ReadonlyArray<InteractionItem>,
  target: ProviderIdentity | null,
  toolCallApi: string | null,
  policy: MessageFingerprintPolicy
): FingerprintMessage[] {
  const messages: FingerprintMessage[] = [];
  const toolCalls = new Map<string, string>();

  for (const item of items) {
    if (item.type === "reasoning") {
      const continuation = compatibleProviderContinuation(item.continuation, target);
      const readable = continuationReadableText(item, continuation);
      const reasoningFingerprint: ReasoningFingerprint = {
        ...(policy.includeItemIds && item.id ? { item_id: item.id } : {}),
        readable_sha256: sha256(readable),
        ...(continuation
          ? { continuation_state_sha256: sha256(stableStringify(continuation)) }
          : {}),
      };
      const previous = messages.at(-1);
      if (
        previous?.role === "assistant"
        && (previous.tool_calls?.length || previous.reasoning_items?.length)
      ) {
        previous.content = appendChatText(previous.content, readable);
        previous.reasoning_items = [...(previous.reasoning_items ?? []), reasoningFingerprint];
        continue;
      }
      messages.push({
        role: "assistant",
        content: readable || null,
        reasoning_items: [reasoningFingerprint],
      });
      continue;
    }
    if (item.type === "tool_result") {
      messages.push({
        role: "tool",
        tool_call_id: toolCalls.get(item.callId) ?? item.callId,
        ...contentField(item.output, item.outputShape),
      });
      continue;
    }
    if (item.type === "tool_call") {
      let assistant = messages.at(-1);
      if (!assistant || assistant.role !== "assistant") {
        assistant = { role: "assistant", content: null };
        messages.push(assistant);
      }
      const id = providerToolCallId(
        item.callId,
        policy.includeItemIds ? item.id : undefined,
        toolCallApi
      );
      const name = toolWireName(item.namespace, item.name);
      assistant.tool_calls = [
        ...(assistant.tool_calls ?? []),
        {
          id,
          type: item.kind,
          function: {
            name,
            arguments: toolArguments(item.kind, item.input, policy.canonicalizeFunctionArguments),
          },
        },
      ];
      toolCalls.set(item.callId, id);
      continue;
    }
    messages.push({
      role: item.role,
      ...contentField(item.content, item.contentShape),
      ...(policy.includeItemIds && item.id ? { item_id: item.id } : {}),
      ...(item.phase ? { phase: item.phase } : {}),
    });
  }
  return messages;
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
        : { type: "image_url", image_url: { url: part.url } }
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

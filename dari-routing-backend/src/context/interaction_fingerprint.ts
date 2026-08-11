import { createHash } from "node:crypto";

import {
  canonicalMessage,
  headHash,
  optionsFingerprints,
  stableStringify,
  type ChatCompletionRequest,
  type ChatMessage,
} from "@mupt-ai/dari-router/policy-engine";

import {
  chatFingerprintResponseFormat,
  chatFingerprintToolChoice,
  chatFingerprintTools,
} from "./chat_fingerprint_controls";
import { assistantMessagePayload, chatHostedToolReplayPayload } from "../protocol/output/chat_completions";
import { internalChatCompletionsToInteraction } from "../protocol/input/chat_completions";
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
  // Loose tier: exclude everything clients may legitimately drop or rewrite
  // (reasoning payloads, item ids, phases) and normalize the rest, so the
  // hash survives echo mutation. Identity-only — never used for warmth.
  loose?: boolean;
};

// The loose tier ignores reasoning and item ids, so provider identity and
// tool-call-id composition cannot influence it: one chain per request.
const LOOSE_POLICY: MessageFingerprintPolicy = {
  includeItemIds: false,
  includePhase: false,
  canonicalizeFunctionArguments: true,
  loose: true,
};

// Salts the loose chain's seed so the two hash tiers can never collide in
// the shared prefix-entry lookup space.
const LOOSE_SEED_SALT = "fp-loose-1";

export type InteractionPrefixContext = {
  chainByModel: ReadonlyMap<string, string[]>;
  itemIndexByHashByModel: ReadonlyMap<string, ReadonlyMap<string, number>>;
  // Client-durable chain for conversation identity, target-independent.
  looseChain: string[];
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
  chains.push(interactionLooseChain(routerId, request));
  return deepestDistinctHashes(chains, ROUTING_PREFIX_HASHES_MAX_COUNT);
}

// The loose (client-durable) chain: what the conversation looks like once
// reasoning payloads, item ids, and provider-specific canonicalization are
// stripped. Distinct seed keeps its hashes disjoint from the strict tier.
export function interactionLooseChain(routerId: string, request: InteractionRequest): string[] {
  let hash = sha256(
    `${headHash(routerId, fingerprintHeadRequest(request))}\u0000${LOOSE_SEED_SALT}`,
  );
  const chain: string[] = [];
  for (const message of looseFingerprintMessages(request.sourceProtocol, request.items)) {
    if (message.role === "system" || message.role === "developer") continue;
    hash = extendFingerprintHash(hash, message);
    chain.push(hash);
  }
  return chain;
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
    looseChain: interactionLooseChain(routerId, request),
    fingerprints: optionsFingerprints(fingerprintHeadRequest(request)),
  };
}

// Loose fingerprints share the strict grouping logic so message boundaries
// stay identical whether or not the client echoed reasoning; the policy just
// drops the volatile fields. Target-independent by construction.
function looseFingerprintMessages(
  sourceProtocol: InteractionRequest["sourceProtocol"],
  items: ReadonlyArray<InteractionItem>,
): FingerprintMessage[] {
  return sourceProtocol === "openai_chat"
    ? fingerprintChatInputMessages(items, null, null, LOOSE_POLICY)
    : fingerprintMessages(items, null, null, LOOSE_POLICY);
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
  let hash = headHash(routerId, fingerprintHeadRequest(request));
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

function fingerprintHeadRequest(
  request: InteractionRequest,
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
    model: request.model,
    messages: systemParts.length > 0
      ? [{ role: "system", content: systemParts.join("\n\n") }]
      : [],
    tools: chatFingerprintTools(request.tools),
    tool_choice: chatFingerprintToolChoice(request.toolChoice),
    response_format: chatFingerprintResponseFormat(request.responseFormat),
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
    ? fingerprintChatEchoMessages(output, target)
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

// A Chat client continues the conversation by echoing the assistant message it
// received, and the next request's chain is fingerprinted from the parsed
// echo. Round-trip the output through the exact wire payload and input parser
// so the stored extension equals that future fingerprint by construction —
// reasoning items regroup, envelope decoding, and composite tool-call ids
// included.
function fingerprintChatEchoMessages(
  output: InteractionOutput,
  target: ProviderIdentity,
): FingerprintMessage[] {
  return fingerprintChatInputMessages(chatEchoItems(output), target, target.api);
}

function chatEchoItems(output: InteractionOutput): InteractionItem[] {
  return internalChatCompletionsToInteraction({
    model: "dari/routing",
    messages: [assistantMessagePayload(output)],
  }).items;
}

// Loose-tier extension for the reply, mirroring interactionLooseChain's
// policy: what the next request's loose chain computes at this depth no
// matter which volatile fields the client's echo keeps.
export function extendInteractionLooseChain(
  lastHash: string,
  output: InteractionOutput,
  sourceProtocol: InteractionRequest["sourceProtocol"],
): string[] {
  let hash = lastHash;
  const extension: string[] = [];
  const items = sourceProtocol === "openai_chat" ? chatEchoItems(output) : output.items;
  for (const message of looseFingerprintMessages(sourceProtocol, items)) {
    if (message.role === "system" || message.role === "developer") continue;
    hash = extendFingerprintHash(hash, message);
    extension.push(hash);
  }
  return extension;
}

// Chat carries reasoning, assistant text, and tool calls in one assistant
// message. Its canonical interaction items intentionally separate those
// concerns, so prefix hashing must regroup one wire message before hashing.
function fingerprintChatInputMessages(
  items: ReadonlyArray<InteractionItem>,
  target: ProviderIdentity | null,
  toolCallApi: string | null,
  policy?: MessageFingerprintPolicy,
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
      if (policy?.loose) continue;
      pendingReasoning.push(reasoningFingerprint(item, target, false));
      pendingReasoningItemIndex = itemIndex;
      continue;
    }
    if (item.type === "message") {
      if (item.role !== "assistant") flushReasoning();
      messages.push({
        role: item.role,
        item_index: itemIndex,
        ...(item.role === "assistant"
          ? normalizedAssistantContentField(item.content, item.contentShape)
          : contentField(item.content, item.contentShape)),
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
      const id = appendToolCall(
        assistant,
        item,
        toolCallApi,
        false,
        policy?.canonicalizeFunctionArguments ?? false,
      );
      toolCalls.set(item.callId, id);
    } else {
      appendHostedToolCall(assistant, item);
    }
  }
  flushReasoning();
  return messages;
}

// Some providers attach whitespace-only text next to tool calls, and clients
// that assemble the reply from stream deltas echo it back as null. Like
// reasoning whitespace, it cannot participate in conversation identity.
function normalizedAssistantContentField(
  content: string | InteractionContent[] | null,
  shape: "string" | "parts" | "null" | "absent"
): Pick<ChatMessage, "content"> {
  const field = contentField(content, shape);
  if (typeof field.content === "string" && field.content.trim() === "") {
    return { content: null };
  }
  return field;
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
      if (policy.loose) continue;
      const continuation = compatibleProviderContinuation(item.continuation, target);
      const readable = continuationReadableText(item, continuation);
      const itemFingerprint = reasoningFingerprint(item, target, policy.includeItemIds);
      const previous = messages.at(-1);
      if (
        previous?.role === "assistant"
        && (previous.tool_calls?.length || previous.reasoning_items?.length)
      ) {
        previous.item_index = itemIndex;
        previous.content = appendFingerprintText(previous.content, readable);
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
      ...(policy.loose && item.role === "assistant"
        ? normalizedAssistantContentField(item.content, item.contentShape)
        : contentField(item.content, item.contentShape)),
      ...(policy.includeItemIds && item.id ? { item_id: item.id } : {}),
      ...(policy.includePhase && item.phase ? { phase: item.phase } : {}),
    });
  }
  return messages;
}

function appendFingerprintText(
  content: ChatMessage["content"],
  text: string,
): ChatMessage["content"] {
  if (!text) return content ?? null;
  if (typeof content === "string") return content ? `${content}\n${text}` : text;
  if (Array.isArray(content)) return [...content, { type: "text", text }];
  return text;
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
  if (continuation?.kind === "anthropic_thinking") return normalizedReadable(continuation.thinking);
  if (continuation?.kind === "anthropic_redacted_thinking") return "";
  return normalizedReadable([...item.summary, ...item.content].join("\n"));
}

// Streamed reasoning reaches clients as delta concatenations whose whitespace
// joins differ from the aggregated response body (part separators, trailing
// newlines), and the client echoes whichever form it saw. Whitespace therefore
// cannot participate in conversation identity.
function normalizedReadable(text: string): string {
  return text.replace(/\s+/g, " ").trim();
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
    content: content.map((part) => {
      if (part.type === "text") return { type: "text", text: part.text };
      if (part.type === "tool_reference") return { type: "text", text: `Referenced tool: ${part.toolName}` };
      return {
        type: "image_url",
        image_url: {
          url: part.url,
          ...(part.detail !== undefined ? { detail: part.detail } : {}),
        },
      };
    }),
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

import {
  prepareCandidates,
  conversationMessages,
  type ActiveLease,
  type PendingLease,
  type CandidateCostEstimate,
  type CandidateModelMetadata,
  type ChainHits,
  type ChatCompletionRequest,
  type PrefixHit,
  type PreviousDecision,
  type PricingLookup,
  type StrategyCandidateResolution,
} from "@dari/router-core";
import { randomUUID } from "node:crypto";


import { requiredCapabilitiesFor } from "../interaction/capabilities";
import { providerIdentityFromModel } from "../interaction/provider_continuation_state";
import type { InteractionRequest, ProviderIdentity } from "../interaction/types";
import { interactionToChatCompletions } from "../protocol/output/chat_completions_request";
import { modelMetadataLookup } from "../providers/pi";
import {
  modelSupportsImageInput,
  modelSupportsHostedWebSearch,
  providerApiCanSerializeResponseFormat,
} from "../providers/model_capabilities";
import { validateRoutingRequest } from "../strategies/routing";
import type { ResolvedRouter } from "../types";
import {
  interactionPrefixContext,
  interactionPrefixLookupHashes,
  type InteractionPrefixContext,
} from "./interaction_fingerprint";
import { pricingLookupForRouter } from "./pricing";

export type RoutingContext = {
  blockDepth: number;
  hits: ChainHits;
  reportingCostEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  // Unexpired lease commitment recovered from this conversation's prefix
  // chain; the runtime serves it without consulting the selector.
  activeLease?: ActiveLease;
  // Next lease prefetched before expiry; adopted when no lease is active.
  pendingLease?: PendingLease;
  pricing: PricingLookup;
  conversationId: string;
  isNewConversation: boolean;
  // Depth of the identity hit that recovered the conversation id (strict or
  // loose tier, warm or merely recent); null for a fresh conversation.
  identityMatchDepth: number | null;
  identityHit?: PrefixHit;
  zdr: boolean;
  candidateResolution: StrategyCandidateResolution;
  prefix: InteractionPrefixContext;
};

// Router resolution only needs lookup hashes. Model-specific chains are
// derived after resolve, when the enabled providers and APIs are known.
export function derivePrefixLookupHashes(
  routerId: string,
  interaction: InteractionRequest,
): string[] {
  try {
    return interactionPrefixLookupHashes(routerId, interaction);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return [];
  }
}

export async function buildRoutingContext(args: {
  routerId: string;
  interaction: InteractionRequest;
  payload: ChatCompletionRequest;
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  explicitConversationId?: string;
  // Warmth freshness is measured from request arrival; callers without a
  // request clock (experiments) default to now.
  receivedAt?: Date;
}): Promise<RoutingContext> {
  const configuredCandidateModels = validateRoutingRequest(
    args.payload,
    args.credentials.enabled_models,
  );
  const metadataLookup = await modelMetadataLookup(args.credentials.model_configs);
  const capabilityLookup = (modelId: string): CandidateModelMetadata => {
    const metadata = metadataLookup(modelId);
    return {
      provider: typeof metadata.model.provider === "string" ? metadata.model.provider : "",
      api: typeof metadata.model.api === "string" ? metadata.model.api : "",
      supportsImageInput: modelSupportsImageInput(metadata),
      supportsHostedWebSearch: modelSupportsHostedWebSearch(metadata),
      supportsStructuredOutput: providerApiCanSerializeResponseFormat(metadata),
      supportedThinkingLevels: metadata.supportedThinkingLevels,
    };
  };
  const prefix = derivePrefixContext({
    routerId: args.routerId,
    interaction: args.interaction,
    candidateModels: configuredCandidateModels,
    metadataLookup,
  });
  const pricing = pricingLookupForRouter(args.credentials);
  // A validated harness identity is authoritative. Matching text from another
  // thread must not contribute cache warmth or selector continuity.
  const prefixHits = (args.credentials.prefix_hits ?? []).filter(
    (hit) => args.explicitConversationId === undefined
      || hit.conversation_id === args.explicitConversationId,
  );
  const prepared = prepareCandidates({
    candidateModels: configuredCandidateModels,
    metadataLookup: capabilityLookup,
    requiredCapabilities: requiredCapabilitiesFor(args.interaction),
    requestedReasoningEffort: args.interaction.reasoning?.effort,
    thinkingEnabled: args.interaction.reasoning?.enabled === true,
    toolChoice: args.interaction.toolChoice,
    modelThinkingLevels: args.credentials.model_thinking_levels,
    strategy: args.credentials.routing_strategy === "custom" ? "custom" : "slm",
    customConfig: args.credentials.custom_config,
    modelPrices: args.credentials.model_prices ?? {},
    pricing,
    averageOutputTokensByModel: Object.fromEntries(
      Object.entries(args.credentials.model_configs ?? {}).map(([model, config]) => [
        model,
        config.average_output_tokens ?? null,
      ]),
    ),
    messages: args.payload.messages ?? [],
    chainsByModel: prefix.chainByModel,
    tailCharsFor: tailCharsLookup(args.interaction, prefix),
    // Resolve returns hits up to the control plane's conversation lookback;
    // core narrows them to the warmth window for cost estimation and keeps the
    // rest for conversation identity and the previous decision.
    prefixHits,
    nowMs: (args.receivedAt ?? new Date()).getTime(),
    looseChain: prefix.looseChain,
    toolChoiceFp: prefix.fingerprints.tool_choice_fp,
    responseFormatFp: prefix.fingerprints.response_format_fp,
    previousDecision: args.previousDecision,
  });
  for (const warning of prepared.warnings) {
    console.error("cache cost estimation failed", warning.error);
  }

  const conversationId = args.explicitConversationId
    ?? prepared.conversationId
    ?? randomUUID();
  // A harness identity always produces an explicit conversation id, so it
  // cannot distinguish a brand-new session from a recovered one on its own.
  // Prefix lookup is already scoped to that id; no recovered conversation
  // therefore means this is its first observed turn.
  const isNewConversation = prepared.conversationId === null;
  return {
    blockDepth: prepared.blockDepth,
    hits: prepared.hits,
    reportingCostEstimates: prepared.costEstimates,
    ...(prepared.previousDecision !== undefined
      ? { previousDecision: prepared.previousDecision }
      : {}),
    ...(prepared.activeLease !== undefined ? { activeLease: prepared.activeLease } : {}),
    ...(prepared.pendingLease !== undefined ? { pendingLease: prepared.pendingLease } : {}),
    pricing,
    conversationId,
    isNewConversation,
    identityMatchDepth: prepared.identityMatchDepth,
    ...(prepared.identityHit !== undefined
      ? { identityHit: prepared.identityHit }
      : {}),
    zdr: args.credentials.zdr === true,
    candidateResolution: prepared.candidateResolution,
    prefix,
  };
}

/**
 * Sizes the provider-visible tail that follows a matched prefix hash.
 *
 * Routing consults at most one hash per candidate — the anchor it actually
 * matched — so this resolves on demand. Sizing every hash in every chain up
 * front re-serialized a slice of the conversation once per message per model,
 * which grew quadratically and dominated router time on long agent sessions.
 * The tail depends only on where it starts, so results are shared across
 * models rather than recomputed per chain.
 */
function tailCharsLookup(
  interaction: InteractionRequest,
  prefix: InteractionPrefixContext,
): (model: string, hash: string) => number | undefined {
  const sizeByItemIndex = new Map<number, number>();
  return (model, hash) => {
    const itemIndex = prefix.itemIndexByHashByModel.get(model)?.get(hash);
    if (itemIndex === undefined) return undefined;
    const cached = sizeByItemIndex.get(itemIndex);
    if (cached !== undefined) return cached;
    const tail = conversationMessages({
      messages: interactionToChatCompletions({
        ...interaction,
        instructions: undefined,
        items: interaction.items.slice(itemIndex + 1),
      }).messages,
    });
    const size = JSON.stringify(tail).length;
    sizeByItemIndex.set(itemIndex, size);
    return size;
  };
}

function derivePrefixContext(args: {
  routerId: string;
  interaction: InteractionRequest;
  candidateModels: string[];
  metadataLookup: Awaited<ReturnType<typeof modelMetadataLookup>>;
}): InteractionPrefixContext {
  try {
    const targets = new Map<string, ProviderIdentity>();
    for (const model of args.candidateModels) {
      targets.set(model, providerIdentityFromModel(args.metadataLookup(model).model));
    }
    return interactionPrefixContext(args.routerId, args.interaction, targets);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return {
      chainByModel: new Map(args.candidateModels.map((model) => [model, []])),
      itemIndexByHashByModel: new Map(
        args.candidateModels.map((model) => [model, new Map<string, number>()]),
      ),
      targetByModel: new Map(),
      looseChain: [],
      fingerprints: { tool_choice_fp: "", response_format_fp: "" },
    };
  }
}

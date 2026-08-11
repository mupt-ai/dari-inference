import {
  conversationBlockCount,
  prepareCandidates,
  type ActiveLease,
  type PendingLease,
  type CandidateCostEstimate,
  type CandidateModelMetadata,
  type ChainHits,
  type PrefixHit,
  type ChatMessage,
  type PreviousDecision,
  type PricingLookup,
  type StrategyCandidateResolution,
} from "@mupt-ai/dari-router/policy-engine";
import { randomUUID } from "node:crypto";

import { requiredCapabilitiesFor } from "../interaction/capabilities";
import { providerIdentityFromModel } from "../interaction/provider_continuation_state";
import type { InteractionRequest, ProviderIdentity } from "../interaction/types";
import { requireCandidateModels } from "../models/ids";
import { modelMetadataLookup } from "../providers/pi";
import {
  modelSupportsImageInput,
  modelSupportsHostedWebSearch,
  providerApiCanSerializeResponseFormat,
} from "../providers/model_capabilities";
import { selectorMessagesForInteraction } from "../strategies/selector_projection";
import type { ResolvedRouter } from "../types";
import {
  interactionPrefixContext,
  interactionPrefixLookupHashes,
  type InteractionPrefixContext,
} from "./interaction_fingerprint";
import { pricingLookupForRouter } from "./pricing";
import { providerPromptAccounting } from "./provider_prompt_accounting";

export type RoutingContext = {
  // Target-independent request depth used only to fence asynchronous lease
  // writes. Provider cache lookback uses providerBlockDepthFor instead.
  leaseDepth: number;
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
  targetsByModel: ReadonlyMap<string, ProviderIdentity>;
  selectorMessages: ChatMessage[];
  providerBlockDepthFor: (model: string) => number;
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
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  explicitConversationId?: string;
  // Warmth freshness is measured from request arrival; callers without a
  // request clock (experiments) default to now.
  receivedAt?: Date;
}): Promise<RoutingContext> {
  const configuredCandidateModels = requireCandidateModels(
    args.credentials.enabled_models,
  );
  const selectorMessages = selectorMessagesForInteraction(args.interaction);
  const leaseDepth = conversationBlockCount({ messages: selectorMessages });
  const metadataLookup = await modelMetadataLookup(args.credentials.model_configs);
  const targetsByModel = new Map<string, ProviderIdentity>();
  for (const model of configuredCandidateModels) {
    targetsByModel.set(
      model,
      providerIdentityFromModel(metadataLookup(model).model),
    );
  }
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
    targetsByModel,
  });
  const promptAccounting = providerPromptAccounting({
    request: args.interaction,
    prefix,
    targetsByModel,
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
    promptAccounting,
    chainsByModel: prefix.chainByModel,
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
    leaseDepth,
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
    targetsByModel,
    selectorMessages,
    providerBlockDepthFor: promptAccounting.providerBlockDepthFor,
  };
}

function derivePrefixContext(args: {
  routerId: string;
  interaction: InteractionRequest;
  targetsByModel: ReadonlyMap<string, ProviderIdentity>;
}): InteractionPrefixContext {
  try {
    return interactionPrefixContext(
      args.routerId,
      args.interaction,
      args.targetsByModel,
    );
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return {
      chainByModel: new Map(
        [...args.targetsByModel].map(([model]) => [model, []]),
      ),
      itemIndexByHashByModel: new Map(
        [...args.targetsByModel].map(
          ([model]) => [model, new Map<string, number>()],
        ),
      ),
      looseChain: [],
      fingerprints: { tool_choice_fp: "", response_format_fp: "" },
    };
  }
}

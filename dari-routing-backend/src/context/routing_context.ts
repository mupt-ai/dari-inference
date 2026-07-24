import {
  prepareCandidates,
  conversationMessages,
  type CandidateCostEstimate,
  type CandidateModelMetadata,
  type ChainHits,
  type ChatCompletionRequest,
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
  pricing: PricingLookup;
  conversationId: string;
  isNewConversation: boolean;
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
    tailCharsByHashByModel: tailCharsByHashByModel(args.interaction, prefix),
    prefixHits: args.credentials.prefix_hits,
    toolChoiceFp: prefix.fingerprints.tool_choice_fp,
    responseFormatFp: prefix.fingerprints.response_format_fp,
    previousDecision: args.previousDecision,
    zdr: args.credentials.zdr === true,
  });
  for (const warning of prepared.warnings) {
    console.error("cache cost estimation failed", warning.error);
  }

  const conversationId = args.explicitConversationId
    ?? prepared.conversationId
    ?? randomUUID();
  const isNewConversation = args.explicitConversationId === undefined
    && prepared.conversationId === null;
  return {
    blockDepth: prepared.blockDepth,
    hits: prepared.hits,
    reportingCostEstimates: prepared.costEstimates,
    ...(prepared.previousDecision !== undefined
      ? { previousDecision: prepared.previousDecision }
      : {}),
    pricing,
    conversationId,
    isNewConversation,
    zdr: args.credentials.zdr === true,
    candidateResolution: prepared.candidateResolution,
    prefix,
  };
}

function tailCharsByHashByModel(
  interaction: InteractionRequest,
  prefix: InteractionPrefixContext,
): ReadonlyMap<string, ReadonlyMap<string, number>> {
  return new Map(
    [...prefix.itemIndexByHashByModel].map(([model, itemIndexes]) => [
      model,
      new Map(
        [...itemIndexes].map(([hash, itemIndex]) => {
          const tail = conversationMessages({
            messages: interactionToChatCompletions({
              ...interaction,
              instructions: undefined,
              items: interaction.items.slice(itemIndex + 1),
            }).messages,
          });
          return [hash, JSON.stringify(tail).length];
        }),
      ),
    ]),
  );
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
      fingerprints: { tool_choice_fp: "", response_format_fp: "" },
    };
  }
}

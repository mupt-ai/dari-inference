import { randomUUID } from "node:crypto";

import { resolveArgs } from "../http/auth";
import { interactionToChatCompletions } from "../interaction/chat_completions";
import { requiredCapabilitiesFor } from "../interaction/capabilities";
import { piMessageToInteractionOutput } from "../interaction/pi_output";
import { providerIdentityFromModel } from "../interaction/provider_continuation_state";
import type { InteractionOutput, InteractionRequest, ProviderIdentity } from "../interaction/types";
import { MIN_SWITCH_SAVINGS_RATIO, pruneSwitchCandidates } from "../pruning/candidate_pruning";
import { resolveCompatibleCandidates } from "../context/compatibility";
import {
  deriveModelChainHits,
  estimateCandidateCosts,
  selectPromptAnchor,
  type ModelPricing,
  type PricingLookup,
} from "../context/cost";
import { errorResponse, HttpError } from "../http/errors";
import { conversationBlockCount, conversationMessages } from "../context/fingerprint";
import {
  interactionPrefixContext,
  interactionPrefixLookupHashes,
  type InteractionPrefixContext,
} from "../context/interaction_fingerprint";
import { selectModelHeuristic } from "../strategies/heuristic";
import { providerForModel } from "../models/ids";
import {
  providerKeyForSelectedModel,
  resolveRouter,
  selectModel,
  validateRoutingRequest,
  type SelectorRun,
} from "../strategies/routing";
import {
  completeInteractionModel,
  modelMetadataLookup,
  streamInteractionModel,
} from "../providers/pi";
import type { ProviderStreamOutcome } from "./provider_stream_outcome";
import { isRecord } from "../types";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import {
  assertCreditAvailableBeforeRouting,
  reportRoutingUsage,
  usageContextFor,
  type RoutingUsageContext,
} from "../telemetry/usage";
import { resolveCustomRuleCandidates } from "../strategies/custom_rules";
import type {
  CandidateCostEstimate,
  ChainHits,
  ChatCompletionRequest,
  PreviousDecision,
  ReasoningEffort,
  ResolvedRouter,
  ResolvedRouterModelConfig,
  RoutingDecision,
  RoutingStrategy,
} from "../types";

export type RoutedCompletionResponseArgs = {
  id: string;
  model: string;
  output: InteractionOutput;
  request: InteractionRequest;
  routing: RoutingDecision;
  conversationId?: string;
};

export type RoutedCompletionStreamArgs = {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  source: ProviderIdentity;
  request: InteractionRequest;
  conversationId?: string;
  onFinal?: (outcome: ProviderStreamOutcome) => void;
};

// The request lifecycle, in order: authenticate, derive safe prefix lookup
// variants, resolve the router, filter candidates for reasoning
// compatibility, build cache-aware cost estimates, prune fake-cheap switch
// candidates (SLM only), decide, then execute against the provider.
export async function handleRoutedCompletion(args: {
  request: Request;
  routerId: string;
  apiKey: string;
  payload: InteractionRequest;
  responseBody: (args: RoutedCompletionResponseArgs) => Record<string, unknown>;
  streamBody: (args: RoutedCompletionStreamArgs) => ReadableStream<Uint8Array>;
}): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const payload = interactionToChatCompletions(args.payload);
    const requestId = args.request.headers.get("x-request-id") ?? randomUUID();
    const lookupHashes = derivePrefixLookupHashes(args.routerId, args.payload);

    const resolveRequest = resolveArgs({ routerId: args.routerId, apiKey: args.apiKey });
    const credentials = await resolveRouter({ ...resolveRequest, prefixHashes: lookupHashes });
    // Agent-session traffic authenticates with a scoped runtime token and is
    // billed by the session worker; only direct API-key calls on a
    // Dari-managed provider key bill org credits here.
    const billable = resolveRequest.organizationId === undefined;

    const configuredCandidateModels = validateRoutingRequest(payload, credentials.enabled_models);
    const metadataLookup = await modelMetadataLookup(credentials.model_configs);
    const compatibleCandidates = resolveCompatibleCandidates({
      request: payload,
      requiredCapabilities: requiredCapabilitiesFor(args.payload),
      candidateModels: configuredCandidateModels,
      metadataLookup,
    });
    const candidateModels = compatibleCandidates.candidateModels;
    const reasoningEffortByModel = compatibleCandidates.reasoningEffortByModel;
    const prefix = derivePrefixContext({
      routerId: args.routerId,
      request: args.payload,
      candidateModels: configuredCandidateModels,
      metadataLookup,
    });
    const zdr = credentials.zdr === true;
    const strategy: RoutingStrategy =
      credentials.routing_strategy === "heuristic" || credentials.routing_strategy === "custom"
        ? credentials.routing_strategy
        : "slm";

    const cost = buildRoutingCostContext({
      payload,
      chainsByModel: prefix.chainByModel,
      fingerprints: prefix.fingerprints,
      credentials,
      candidateModels,
      zdr,
      reasoningEffortByModel,
    });

    // Remove fake-cheap switch candidates before the SLM selector ever sees
    // them; custom routers prune in the custom rules resolver; heuristic
    // scoring is already cache-aware.
    const pruning =
      strategy === "slm"
        ? pruneSwitchCandidates({
            candidateModels,
            costEstimates: cost.costEstimates,
            previousDecision: cost.previousDecision,
            minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
          })
        : null;

    reporter = new RequestReporter({
      requestId,
      credentials,
      routerId: args.routerId,
      payload,
      interaction: args.payload,
      blockDepth: cost.blockDepth,
      zdr,
      strategy,
      receivedAt,
      startedMs,
      conversationId: cost.conversationId,
      hits: cost.hits,
      evals: credentials.evals ?? [],
      costEstimates: cost.costEstimates,
      pruning: pruning?.audit ?? null,
      previousDecision: cost.previousDecision,
      pricing: cost.pricing,
      chainByModel: prefix.chainByModel,
      targetByModel: prefix.targetByModel,
      fingerprints: prefix.fingerprints,
      reasoningEffortByModel,
    });
    const activeReporter = reporter;

    // Reject before the routing decision when every selection would be
    // credit-gated anyway, so exhausted orgs cannot burn selector spend.
    // Placed after reporter creation so the 402 lands in routing logs.
    assertCreditAvailableBeforeRouting(billable, credentials);

    let decision: RoutingDecision;
    try {
      const routed = await routeDecision({
        strategy,
        payload,
        candidateModels: pruning?.candidateModels ?? candidateModels,
        credentials,
        previousDecision: cost.previousDecision,
        costEstimates: pruning?.costEstimates ?? cost.costEstimates,
        conversationId: cost.conversationId,
      });
      // All paths attach their decision so provider failures and prefix
      // entries are attributed correctly; only selector-backed strategies
      // have selector telemetry.
      if (routed.run) {
        activeReporter.attachSelectorRun(routed.run);
      } else {
        activeReporter.attachDecision(routed.decision);
      }
      if (routed.details) {
        activeReporter.attachDecisionDetails(routed.details);
      }
      decision = routed.decision;
    } catch (error) {
      const decisionDetails = isRecord(error) && isRecord(error.decisionDetails) ? error.decisionDetails : null;
      if (decisionDetails) {
        activeReporter.attachDecisionDetails(decisionDetails);
      }
      activeReporter.reportSelectorFailure(error);
      throw error;
    }

    const execution = prepareProviderExecution({
      decision,
      credentials,
      billable,
      routerId: args.routerId,
      pricing: cost.pricing,
      conversationId: cost.conversationId,
      promptCacheKey: payload.prompt_cache_key,
    });
    if (payload.stream) {
      return await executeStreaming({
        requestId,
        interaction: args.payload,
        decision,
        execution,
        reporter: activeReporter,
        responseBody: args.responseBody,
        streamBody: args.streamBody,
      });
    }
    return await executeNonStreaming({
      requestId,
      interaction: args.payload,
      decision,
      execution,
      reporter: activeReporter,
      responseBody: args.responseBody,
    });
  } catch (error) {
    // Post-resolution failures (missing provider key, thrown provider calls)
    // are still logged; paths that already reported are no-ops here.
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}

// Fingerprinting must never fail a request; degrade to no lookup/tracking.
function derivePrefixLookupHashes(routerId: string, request: InteractionRequest): string[] {
  try {
    return interactionPrefixLookupHashes(routerId, request);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return [];
  }
}

function derivePrefixContext(args: {
  routerId: string;
  request: InteractionRequest;
  candidateModels: string[];
  metadataLookup: Awaited<ReturnType<typeof modelMetadataLookup>>;
}): InteractionPrefixContext {
  try {
    const targets = new Map<string, ProviderIdentity>();
    for (const model of args.candidateModels) {
      targets.set(model, providerIdentityFromModel(args.metadataLookup(model).model));
    }
    return interactionPrefixContext(args.routerId, args.request, targets);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
    return {
      chainByModel: new Map(args.candidateModels.map((model) => [model, []])),
      targetByModel: new Map(),
      fingerprints: { tool_choice_fp: "", response_format_fp: "" },
    };
  }
}

type RoutingCostContext = {
  blockDepth: number;
  hits: ChainHits;
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  pricing: PricingLookup | null;
  conversationId: string;
};

// Hit derivation and cost estimation degrade to cold/no estimates on any
// error; they must never fail the request.
function buildRoutingCostContext(args: {
  payload: ChatCompletionRequest;
  chainsByModel: ReadonlyMap<string, string[]>;
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
  credentials: ResolvedRouter;
  candidateModels: string[];
  zdr: boolean;
  reasoningEffortByModel: ReadonlyMap<string, ReasoningEffort | undefined>;
}): RoutingCostContext {
  const blockDepth = conversationBlockCount(args.payload);
  let hits: ChainHits = { perModel: new Map(), perModelBuckets: new Map() };
  let costEstimates: CandidateCostEstimate[] = [];
  let previousDecision: PreviousDecision | undefined;
  let pricing: PricingLookup | null = null;
  let conversationId: string = randomUUID();
  try {
    hits = deriveModelChainHits(args.chainsByModel, args.credentials.prefix_hits);
    if (hits.deepest) {
      conversationId = hits.deepest.entry.conversation_id;
      if (args.candidateModels.includes(hits.deepest.entry.model)) {
        previousDecision = {
          model: hits.deepest.entry.model,
          // Stored reasons can paraphrase user content. The backend already
          // serves NULL reasons for ZDR routers; this guards the same
          // invariant runtime-side.
          reason: args.zdr ? "" : (hits.deepest.entry.reason ?? ""),
        };
      }
    }
    pricing = catalogPricingLookup(args.credentials);
    const conversation = conversationMessages(args.payload);
    const newTailCharsByModel = new Map(args.candidateModels.map((model) => {
      const reasoningBucket = args.reasoningEffortByModel.get(model) ?? "off";
      const anchor = selectPromptAnchor(hits, model, reasoningBucket);
      // Cold starts deliberately include system messages: the provider
      // charges for them, while warm anchors already count them.
      const tail = anchor ? conversation.slice(anchor.depth) : args.payload.messages ?? [];
      return [model, JSON.stringify(tail).length];
    }));
    costEstimates = estimateCandidateCosts({
      candidates: args.candidateModels,
      hits,
      incomingBlockCount: blockDepth,
      newTailCharsByModel,
      toolChoiceFp: args.fingerprints.tool_choice_fp,
      responseFormatFp: args.fingerprints.response_format_fp,
      pricing,
      reasoningEffortByModel: args.reasoningEffortByModel,
    });
  } catch (error) {
    console.error("cache cost estimation failed", error);
  }
  return { blockDepth, hits, costEstimates, previousDecision, pricing, conversationId };
}

// Heuristic routers decide deterministically without the selector LLM;
// custom routers run the selector over the user's rule models only.
async function routeDecision(args: {
  strategy: RoutingStrategy;
  payload: ChatCompletionRequest;
  candidateModels: string[];
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  costEstimates: CandidateCostEstimate[];
  conversationId: string;
}): Promise<{ decision: RoutingDecision; run?: SelectorRun; details?: Record<string, unknown> }> {
  if (args.strategy === "heuristic") {
    if (!args.credentials.heuristic_config) {
      throw new HttpError(502, "Router heuristic configuration is missing.", "heuristic_config_missing");
    }
    return {
      decision: selectModelHeuristic({
        request: args.payload,
        candidateModels: args.candidateModels,
        evals: args.credentials.evals ?? [],
        config: args.credentials.heuristic_config,
        modelPrices: args.credentials.model_prices ?? {},
        costEstimates: args.costEstimates,
      }),
    };
  }
  if (args.strategy === "custom") {
    const config = args.credentials.custom_config;
    if (!config || !Array.isArray(config.rules) || config.rules.length === 0) {
      throw new HttpError(502, "Router custom rule configuration is missing.", "custom_config_missing");
    }
    const resolved = resolveCustomRuleCandidates({
      config,
      candidateModels: args.candidateModels,
      costEstimates: args.costEstimates,
      previousDecision: args.previousDecision,
      modelPrices: args.credentials.model_prices ?? {},
    });
    if (resolved.candidateModels.length === 0) {
      const error = new HttpError(
        502,
        "No custom routing rule or default model is routable for this request.",
        "custom_no_routable_candidates"
      ) as HttpError & { decisionDetails?: Record<string, unknown> };
      error.decisionDetails = { custom_rules: resolved.audit };
      throw error;
    }
    const run = await selectModel({
      request: args.payload,
      candidateModels: resolved.candidateModels,
      evals: args.credentials.evals ?? [],
      previousDecision: args.previousDecision,
      costEstimates: resolved.costEstimates,
      customRules: resolved.rules,
      defaultModel: resolved.defaultModel,
      sessionId: args.conversationId,
    });
    return { decision: run.decision, run, details: { custom_rules: resolved.audit } };
  }
  const run = await selectModel({
    request: args.payload,
    candidateModels: args.candidateModels,
    evals: args.credentials.evals ?? [],
    previousDecision: args.previousDecision,
    costEstimates: args.costEstimates,
    sessionId: args.conversationId,
  });
  return { decision: run.decision, run };
}

type ProviderExecution = {
  model: string;
  apiKey: string;
  pricing: ModelPricing | null;
  config: ResolvedRouterModelConfig | undefined;
  conversationId: string;
  sessionId: string;
  usageContext: RoutingUsageContext | undefined;
  headers: Record<string, string>;
};

function prepareProviderExecution(args: {
  decision: RoutingDecision;
  credentials: ResolvedRouter;
  billable: boolean;
  routerId: string;
  pricing: PricingLookup | null;
  conversationId: string;
  promptCacheKey?: string;
}): ProviderExecution {
  const model = args.decision.selectedModel;
  // A provider missing from provider_key_sources counts as a user key:
  // never bill or gate a key source the control plane did not declare.
  const keySource = args.credentials.provider_key_sources?.[providerForModel(model)] ?? "user";
  const usageContext = usageContextFor({
    billable: args.billable,
    credentials: args.credentials,
    routerId: args.routerId,
    selectedModel: model,
    keySource,
  });
  return {
    model,
    apiKey: providerKeyForSelectedModel({ selectedModel: model, credentials: args.credentials }),
    pricing: selectedModelPricing(args.pricing, args.credentials, model),
    config: args.credentials.model_configs?.[model],
    conversationId: args.conversationId,
    sessionId: args.promptCacheKey?.trim() ? args.promptCacheKey : args.conversationId,
    usageContext,
    headers: {
      "X-Dari-Selected-Model": model,
      "X-Dari-Provider-Key-Source": keySource,
      "X-Dari-Conversation-Id": args.conversationId,
    },
  };
}

// Streams respond 200 immediately; the caller-protocol serializer reports
// the terminal outcome through onFinal once the provider finishes.
async function executeStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  responseBody: (args: RoutedCompletionResponseArgs) => Record<string, unknown>;
  streamBody: (args: RoutedCompletionStreamArgs) => ReadableStream<Uint8Array>;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  const providerStream = await streamInteractionModel({
    model: execution.model,
    request: args.interaction,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.sessionId,
  });
  return new Response(
    args.streamBody({
      id: args.requestId,
      model: execution.model,
      routing: args.decision,
      events: providerStream.events,
      source: providerStream.source,
      request: args.interaction,
      conversationId: execution.conversationId,
      onFinal: (outcome) => {
        const responseBody =
          outcome.status === "completed"
            ? args.responseBody({
                id: args.requestId,
                model: execution.model,
                output: outcome.output,
                request: args.interaction,
                routing: args.decision,
                conversationId: execution.conversationId,
              })
            : undefined;
        reporter.reportProviderOutcome({
          ...outcome,
          providerLatencyMs: Date.now() - providerStartedMs,
          responseBody,
        });
        if (execution.usageContext && outcome.status === "completed") {
          void reportRoutingUsage(execution.usageContext, outcome.message);
        }
      },
    }),
    {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        ...execution.headers,
      },
    }
  );
}

async function executeNonStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  responseBody: (args: RoutedCompletionResponseArgs) => Record<string, unknown>;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  const providerCompletion = await completeInteractionModel({
    model: execution.model,
    request: args.interaction,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.sessionId,
  });
  const { message } = providerCompletion;
  const providerLatencyMs = Date.now() - providerStartedMs;
  if (message.stopReason === "error" || message.stopReason === "aborted") {
    reporter.reportProviderOutcome({ status: "provider_error", message, providerLatencyMs });
    throw new HttpError(502, providerErrorMessage(message), "provider_execution_failed");
  }
  const output = piMessageToInteractionOutput(message, providerCompletion.source, args.interaction);
  const responseBody = args.responseBody({
    id: args.requestId,
    model: execution.model,
    output,
    request: args.interaction,
    routing: args.decision,
    conversationId: execution.conversationId,
  });
  reporter.reportProviderOutcome({ status: "completed", message, output, responseBody, providerLatencyMs });
  if (execution.usageContext) await reportRoutingUsage(execution.usageContext, message);
  return Response.json(responseBody, { headers: execution.headers });
}

function catalogPricingLookup(credentials: ResolvedRouter): PricingLookup {
  return (model: string): ModelPricing | null => modelPricingOverride(credentials, model);
}

function selectedModelPricing(
  pricing: PricingLookup | null,
  credentials: ResolvedRouter,
  model: string
): ModelPricing | null {
  return pricing?.(model) ?? modelPricingOverride(credentials, model);
}

function modelPricingOverride(credentials: ResolvedRouter, model: string): ModelPricing | null {
  const price = credentials.model_prices?.[model];
  if (!price || typeof price.input !== "number" || typeof price.output !== "number") return null;
  // Null cached rates mean the provider publishes none: bill cached prompt
  // buckets at the input rate, never for free.
  return {
    input: price.input,
    output: price.output,
    cacheRead: price.cached_input ?? price.input,
    cacheWrite: price.cache_write ?? price.input,
  };
}

function providerErrorMessage(message: Record<string, unknown>): string {
  return typeof message.errorMessage === "string" && message.errorMessage.trim()
    ? scrubSecrets(message.errorMessage)
    : "Provider request failed.";
}

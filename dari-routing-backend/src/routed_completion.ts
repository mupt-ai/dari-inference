import { randomUUID } from "node:crypto";

import { bearerToken, resolveArgs } from "./auth";
import { resolveReasoningCompatibleCandidates } from "./compatibility";
import { deriveChainHits, estimateCandidateCosts, type ModelPricing, type PricingLookup } from "./cost";
import { errorResponse, HttpError } from "./errors";
import {
  conversationBlockCount,
  conversationMessages,
  optionsFingerprints,
  prefixChain,
} from "./fingerprint";
import { selectModelHeuristic } from "./heuristic";
import { providerForModel } from "./model";
import { completeModel, modelMetadataLookup, streamModel } from "./pi";
import { RequestReporter, scrubSecrets } from "./report";
import {
  providerKeyForSelectedModel,
  resolveRouter,
  selectModel,
  validateRoutingRequest,
  type SelectorRun,
} from "./routing";
import { assertCreditAvailableBeforeRouting, reportRoutingUsage, usageContextFor } from "./usage";
import type {
  CandidateCostEstimate,
  ChainHits,
  ChatCompletionRequest,
  PreviousDecision,
  ResolvedRouter,
  RoutingDecision,
} from "./types";

export type RoutedCompletionResponseArgs = {
  id: string;
  model: string;
  message: Record<string, unknown>;
  routing: RoutingDecision;
  conversationId?: string;
};

export type RoutedCompletionStreamArgs = {
  id: string;
  model: string;
  routing: RoutingDecision;
  events: AsyncIterable<Record<string, unknown>>;
  conversationId?: string;
  onFinal?: (finalMessage: Record<string, unknown> | null, errored: boolean) => void;
};

export async function handleRoutedCompletion(args: {
  request: Request;
  routerId: string;
  payload: ChatCompletionRequest;
  responseBody: (args: RoutedCompletionResponseArgs) => Record<string, unknown>;
  streamBody: (args: RoutedCompletionStreamArgs) => ReadableStream<Uint8Array>;
  streamContentType: string;
}): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const apiKey = bearerToken(args.request.headers);
    const payload = args.payload;

    // Fingerprinting must never fail a request; degrade to no tracking.
    let chain: string[] = [];
    let fingerprints = { tool_choice_fp: "", response_format_fp: "" };
    try {
      chain = prefixChain(args.routerId, payload);
      fingerprints = optionsFingerprints(payload);
    } catch (error) {
      console.error("prefix fingerprinting failed", error);
    }

    const resolveRequest = resolveArgs({ routerId: args.routerId, apiKey });
    const credentials = await resolveRouter({ ...resolveRequest, prefixHashes: chain });
    // Agent-session traffic authenticates with a scoped runtime token and is
    // billed by the session worker; only direct API-key calls on a
    // Dari-managed provider key bill org credits here.
    const billable = resolveRequest.organizationId === undefined;
    const configuredCandidateModels = validateRoutingRequest(payload, credentials.enabled_models);
    const compatibleCandidates = resolveReasoningCompatibleCandidates({
      request: payload,
      candidateModels: configuredCandidateModels,
      metadataLookup: await modelMetadataLookup(credentials.model_configs),
    });
    const candidateModels = compatibleCandidates.candidateModels;
    const zdr = credentials.zdr === true;
    const strategy = credentials.routing_strategy === "heuristic" ? "heuristic" : "slm";
    const requestId = args.request.headers.get("x-request-id") ?? randomUUID();

    // Hit derivation and cost estimation also degrade to cold on any error.
    let hits: ChainHits = { perModel: new Map(), perModelBuckets: new Map() };
    let costEstimates: CandidateCostEstimate[] = [];
    let previousDecision: PreviousDecision | undefined;
    let pricing: PricingLookup | null = null;
    let conversationId: string = randomUUID();
    const blockDepth = conversationBlockCount(payload);
    try {
      hits = deriveChainHits(chain, credentials.prefix_hits);
      if (hits.deepest) {
        conversationId = hits.deepest.entry.conversation_id;
        if (candidateModels.includes(hits.deepest.entry.model)) {
          previousDecision = {
            model: hits.deepest.entry.model,
            // Stored reasons can paraphrase user content. The backend already
            // serves NULL reasons for ZDR routers; this guards the same
            // invariant runtime-side.
            reason: zdr ? "" : (hits.deepest.entry.reason ?? ""),
          };
        }
      }
      pricing = catalogPricingLookup(credentials);
      const conversation = conversationMessages(payload);
      // Cold starts (no hit) deliberately include system messages in the
      // tail: the provider charges for them, and warm estimates only omit
      // them because they are already inside the hit's provider-counted
      // prompt_tokens.
      const newTail = hits.deepest ? conversation.slice(hits.deepest.depth) : payload.messages ?? [];
      costEstimates = estimateCandidateCosts({
        candidates: candidateModels,
        hits,
        incomingBlockCount: blockDepth,
        newTailChars: JSON.stringify(newTail).length,
        toolChoiceFp: fingerprints.tool_choice_fp,
        responseFormatFp: fingerprints.response_format_fp,
        pricing,
        reasoningEffortByModel: compatibleCandidates.reasoningEffortByModel,
      });
    } catch (error) {
      console.error("cache cost estimation failed", error);
    }

    reporter = new RequestReporter({
      requestId,
      credentials,
      routerId: args.routerId,
      payload,
      blockDepth,
      zdr,
      strategy,
      receivedAt,
      startedMs,
      conversationId,
      hits,
      evals: credentials.evals ?? [],
      costEstimates,
      previousDecision,
      pricing,
      chain,
      fingerprints,
      reasoningEffortByModel: compatibleCandidates.reasoningEffortByModel,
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
        candidateModels,
        credentials,
        previousDecision,
        costEstimates,
        conversationId,
      });
      // Both paths attach their decision so provider failures and prefix
      // entries are attributed correctly; only SLM has selector telemetry.
      if (routed.run) {
        activeReporter.attachSelectorRun(routed.run);
      } else {
        activeReporter.attachDecision(routed.decision);
      }
      decision = routed.decision;
    } catch (error) {
      activeReporter.reportSelectorFailure(error);
      throw error;
    }

    // A provider missing from provider_key_sources counts as a user key:
    // never bill or gate a key source the control plane did not declare.
    const keySource = credentials.provider_key_sources?.[providerForModel(decision.selectedModel)] ?? "user";
    const usageContext = usageContextFor({ billable, credentials, routerId: args.routerId, selectedModel: decision.selectedModel, keySource });
    const selectedApiKey = providerKeyForSelectedModel({ selectedModel: decision.selectedModel, credentials });
    const providerSessionId =
      typeof payload.prompt_cache_key === "string" && payload.prompt_cache_key.trim()
        ? payload.prompt_cache_key
        : conversationId;
    const routingHeaders = {
      "X-Dari-Selected-Model": decision.selectedModel,
      "X-Dari-Provider-Key-Source": keySource,
      "X-Dari-Conversation-Id": conversationId,
    };

    if (payload.stream) {
      const providerStartedMs = Date.now();
      const events = await streamModel({
        model: decision.selectedModel,
        request: payload,
        apiKey: selectedApiKey,
        pricing: selectedModelPricing(pricing, credentials, decision.selectedModel),
        config: credentials.model_configs?.[decision.selectedModel],
        sessionId: providerSessionId,
      });
      return new Response(
        args.streamBody({
          id: requestId,
          model: decision.selectedModel,
          routing: decision,
          events,
          conversationId,
          onFinal: (finalMessage, errored) => {
            const responseBody =
              finalMessage && !errored
                ? args.responseBody({
                    id: requestId,
                    model: decision.selectedModel,
                    message: finalMessage,
                    routing: decision,
                    conversationId,
                  })
                : undefined;
            activeReporter.reportProviderOutcome({
              message: finalMessage,
              errored,
              providerLatencyMs: Date.now() - providerStartedMs,
              responseBody,
            });
            // Bill once when the provider finished the generation, including
            // when the client disconnected after the done event; errored,
            // aborted, and mid-generation-disconnect streams are not billed.
            if (
              usageContext &&
              finalMessage &&
              !errored &&
              finalMessage.stopReason !== "error" &&
              finalMessage.stopReason !== "aborted"
            ) {
              void reportRoutingUsage(usageContext, finalMessage);
            }
          },
        }),
        {
          headers: {
            "Content-Type": args.streamContentType,
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            ...routingHeaders,
          },
        }
      );
    }

    const providerStartedMs = Date.now();
    const message = await completeModel({
      model: decision.selectedModel,
      request: payload,
      apiKey: selectedApiKey,
      pricing: selectedModelPricing(pricing, credentials, decision.selectedModel),
      config: credentials.model_configs?.[decision.selectedModel],
      sessionId: providerSessionId,
    });
    const providerLatencyMs = Date.now() - providerStartedMs;
    if (message.stopReason === "error" || message.stopReason === "aborted") {
      activeReporter.reportProviderOutcome({ message, providerLatencyMs });
      throw new HttpError(502, providerErrorMessage(message), "provider_execution_failed");
    }
    const responseBody = args.responseBody({
      id: requestId,
      model: decision.selectedModel,
      message,
      routing: decision,
      conversationId,
    });
    activeReporter.reportProviderOutcome({ message, responseBody, providerLatencyMs });
    if (usageContext) await reportRoutingUsage(usageContext, message);
    return Response.json(responseBody, { headers: routingHeaders });
  } catch (error) {
    // Post-resolution failures (missing provider key, thrown provider calls)
    // are still logged; paths that already reported are no-ops here.
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}

// Heuristic routers decide deterministically without the selector LLM.
async function routeDecision(args: {
  strategy: "slm" | "heuristic";
  payload: ChatCompletionRequest;
  candidateModels: string[];
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  costEstimates: CandidateCostEstimate[];
  conversationId: string;
}): Promise<{ decision: RoutingDecision; run?: SelectorRun }> {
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

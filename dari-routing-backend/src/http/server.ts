import { createHmac, randomUUID, timingSafeEqual } from "node:crypto";

import { MIN_SWITCH_SAVINGS_RATIO, pruneSwitchCandidates } from "../pruning/candidate_pruning";
import { resolveReasoningCompatibleCandidates } from "../context/compatibility";
import { deriveChainHits, estimateCandidateCosts, type ModelPricing, type PricingLookup } from "../context/cost";
import { errorResponse, HttpError } from "./errors";
import {
  conversationBlockCount,
  conversationMessages,
  optionsFingerprints,
  prefixChain,
} from "../context/fingerprint";
import { selectModelHeuristic } from "../strategies/heuristic";
import { providerForModel } from "../models/ids";
import {
  providerKeyForSelectedModel,
  resolveRouter,
  selectModel,
  validateRoutingRequest,
  type SelectorRun,
} from "../strategies/routing";
import { chatCompletionResponse, sseStream } from "../providers/openai";
import { completeModel, modelMetadataLookup, streamModel } from "../providers/pi";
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

const port = Number(process.env.PORT ?? "8080");

export async function handleRequest(request: Request): Promise<Response> {
  const url = new URL(request.url);
  if (request.method === "GET" && (url.pathname === "/healthz" || url.pathname === "/health")) {
    return Response.json({ status: "ok" });
  }
  const match = url.pathname.match(/^\/([^/]+)\/chat\/completions$/);
  if (request.method === "POST" && match) {
    return await handleChatCompletions(request, match[1]);
  }
  return errorResponse(new HttpError(404, "Not found", "not_found"));
}

// The request lifecycle, in order: authenticate and parse, fingerprint the
// prefix chain, resolve the router, filter candidates for reasoning
// compatibility, build cache-aware cost estimates, prune fake-cheap switch
// candidates (SLM only), decide, then execute against the provider.
async function handleChatCompletions(request: Request, routerId: string): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const apiKey = bearerToken(request.headers);
    const payload = await parseJson(request);
    const requestId = request.headers.get("x-request-id") ?? randomUUID();
    const { chain, fingerprints } = derivePrefixContext(routerId, payload);

    const resolveRequest = resolveArgs({ routerId, apiKey });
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
    const reasoningEffortByModel = compatibleCandidates.reasoningEffortByModel;
    const zdr = credentials.zdr === true;
    const strategy: RoutingStrategy =
      credentials.routing_strategy === "heuristic" || credentials.routing_strategy === "custom"
        ? credentials.routing_strategy
        : "slm";

    const cost = buildRoutingCostContext({
      payload,
      chain,
      fingerprints,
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
      routerId,
      payload,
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
      chain,
      fingerprints,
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
      routerId,
      pricing: cost.pricing,
      conversationId: cost.conversationId,
    });
    if (payload.stream) {
      return await executeStreaming({ requestId, payload, decision, execution, reporter: activeReporter });
    }
    return await executeNonStreaming({ requestId, payload, decision, execution, reporter: activeReporter });
  } catch (error) {
    // Post-resolution failures (missing provider key, thrown provider calls)
    // are still logged; paths that already reported are no-ops here.
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}

type PrefixContext = {
  chain: string[];
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
};

// Fingerprinting must never fail a request; degrade to no tracking.
function derivePrefixContext(routerId: string, payload: ChatCompletionRequest): PrefixContext {
  let chain: string[] = [];
  let fingerprints = { tool_choice_fp: "", response_format_fp: "" };
  try {
    chain = prefixChain(routerId, payload);
    fingerprints = optionsFingerprints(payload);
  } catch (error) {
    console.error("prefix fingerprinting failed", error);
  }
  return { chain, fingerprints };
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
  chain: string[];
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
    hits = deriveChainHits(args.chain, args.credentials.prefix_hits);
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
    // Cold starts (no hit) deliberately include system messages in the
    // tail: the provider charges for them, and warm estimates only omit
    // them because they are already inside the hit's provider-counted
    // prompt_tokens.
    const newTail = hits.deepest ? conversation.slice(hits.deepest.depth) : args.payload.messages ?? [];
    costEstimates = estimateCandidateCosts({
      candidates: args.candidateModels,
      hits,
      incomingBlockCount: blockDepth,
      newTailChars: JSON.stringify(newTail).length,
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
    usageContext,
    headers: {
      "X-Dari-Selected-Model": model,
      "X-Dari-Provider-Key-Source": keySource,
      "X-Dari-Conversation-Id": args.conversationId,
    },
  };
}

// Streams respond 200 immediately; the terminal outcome (report and billing)
// is classified in sseStream's onFinal hook once the provider finishes.
async function executeStreaming(args: {
  requestId: string;
  payload: ChatCompletionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  const events = await streamModel({
    model: execution.model,
    request: args.payload,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.conversationId,
  });
  return new Response(
    sseStream({
      id: args.requestId,
      model: execution.model,
      routing: args.decision,
      events,
      conversationId: execution.conversationId,
      onFinal: (finalMessage, errored) => {
        reporter.reportProviderOutcome({
          message: finalMessage,
          errored,
          providerLatencyMs: Date.now() - providerStartedMs,
        });
        // Bill once when the provider finished the generation, including
        // when the client disconnected after the done event; errored,
        // aborted, and mid-generation-disconnect streams are not billed.
        if (
          execution.usageContext &&
          finalMessage &&
          !errored &&
          finalMessage.stopReason !== "error" &&
          finalMessage.stopReason !== "aborted"
        ) {
          void reportRoutingUsage(execution.usageContext, finalMessage);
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
  payload: ChatCompletionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  const message = await completeModel({
    model: execution.model,
    request: args.payload,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.conversationId,
  });
  const providerLatencyMs = Date.now() - providerStartedMs;
  if (message.stopReason === "error" || message.stopReason === "aborted") {
    reporter.reportProviderOutcome({ message, providerLatencyMs });
    throw new HttpError(502, providerErrorMessage(message), "provider_execution_failed");
  }
  const responseBody = chatCompletionResponse({
    id: args.requestId,
    model: execution.model,
    message,
    routing: args.decision,
    conversationId: execution.conversationId,
  });
  reporter.reportProviderOutcome({ message, responseBody, providerLatencyMs });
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

function resolveArgs(args: { routerId: string; apiKey: string }): {
  routerId: string;
  apiKey?: string;
  organizationId?: string;
} {
  const internalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  const runtimeToken = internalToken ? verifyRuntimeRoutingToken(args.apiKey, internalToken, args.routerId) : null;
  if (runtimeToken) {
    return { routerId: args.routerId, organizationId: runtimeToken.organizationId };
  }
  if (internalToken && constantTimeEquals(args.apiKey, internalToken)) {
    throw new HttpError(401, "Agent routing requires a scoped runtime token.", "authentication_error");
  }
  return { routerId: args.routerId, apiKey: args.apiKey };
}

function verifyRuntimeRoutingToken(token: string, secret: string, routerId: string): { organizationId: string } | null {
  const prefix = "dari_runtime_";
  if (!token.startsWith(prefix)) return null;
  const body = token.slice(prefix.length);
  const separator = body.lastIndexOf(".");
  if (separator <= 0) return null;
  const payloadText = body.slice(0, separator);
  const signature = body.slice(separator + 1);
  const expected = base64url(createHmac("sha256", secret).update(payloadText).digest());
  if (!constantTimeEquals(signature, expected)) return null;
  let payload: unknown;
  try {
    payload = JSON.parse(Buffer.from(payloadText, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  if (!payload || typeof payload !== "object") return null;
  const data = payload as Record<string, unknown>;
  if (data.router_id !== routerId) return null;
  if (typeof data.organization_id !== "string" || !data.organization_id.trim()) return null;
  if (typeof data.exp !== "number" || data.exp < Math.floor(Date.now() / 1000)) return null;
  return { organizationId: data.organization_id.trim() };
}

function base64url(bytes: Buffer): string {
  return bytes.toString("base64url");
}

function constantTimeEquals(candidate: string, expected: string): boolean {
  const candidateBytes = Buffer.from(candidate);
  const expectedBytes = Buffer.from(expected);
  return candidateBytes.length === expectedBytes.length && timingSafeEqual(candidateBytes, expectedBytes);
}

function bearerToken(headers: Headers): string {
  const value = headers.get("authorization") ?? "";
  const [scheme, token] = value.split(/\s+/, 2);
  if (scheme?.toLowerCase() !== "bearer" || !token) {
    throw new HttpError(401, "Missing or invalid routing API key.", "authentication_error");
  }
  return token;
}

function providerErrorMessage(message: Record<string, unknown>): string {
  return typeof message.errorMessage === "string" && message.errorMessage.trim()
    ? scrubSecrets(message.errorMessage)
    : "Provider request failed.";
}

async function parseJson(request: Request): Promise<ChatCompletionRequest> {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    throw new HttpError(400, "Request body must be valid JSON.", "invalid_request_error");
  }
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new HttpError(400, "Request body must be a JSON object.", "invalid_request_error");
  }
  return payload as ChatCompletionRequest;
}

export function startServer(listenPort: number = port) {
  // The SLM selector runs before the first response byte is written, and
  // provider streams can stay silent while a routed model reasons. Both can
  // exceed Bun's default 10s idleTimeout, which closes the socket mid-request,
  // so disable it; request lifetimes stay bounded by client and infra timeouts.
  return Bun.serve({ port: listenPort, fetch: handleRequest, idleTimeout: 0 });
}

if (import.meta.main) {
  startServer();
  console.log(`dari-routing-backend listening on ${port}`);
}

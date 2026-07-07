import { createHmac, randomUUID, timingSafeEqual } from "node:crypto";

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
import {
  providerKeyForSelectedModel,
  resolveRouter,
  selectModel,
  validateRoutingRequest,
  type SelectorRun,
} from "./routing";
import { chatCompletionResponse, sseStream } from "./openai";
import { completeModel, modelMetadataLookup, modelPricingLookup, streamModel } from "./pi";
import { RequestReporter, scrubSecrets } from "./report";
import { assertCreditAvailableBeforeRouting, reportRoutingUsage, usageContextFor } from "./usage";
import type {
  CandidateCostEstimate,
  ChainHits,
  ChatCompletionRequest,
  PreviousDecision,
  ResolvedRouter,
  RoutingDecision,
} from "./types";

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

async function handleChatCompletions(request: Request, routerId: string): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const apiKey = bearerToken(request.headers);
    const payload = await parseJson(request);

    // Fingerprinting must never fail a request; degrade to no tracking.
    let chain: string[] = [];
    let fingerprints = { tool_choice_fp: "", response_format_fp: "" };
    try {
      chain = prefixChain(routerId, payload);
      fingerprints = optionsFingerprints(payload);
    } catch (error) {
      console.error("prefix fingerprinting failed", error);
    }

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
    const zdr = credentials.zdr === true;
    const strategy = credentials.routing_strategy === "heuristic" ? "heuristic" : "slm";
    const requestId = request.headers.get("x-request-id") ?? randomUUID();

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
      pricing = pricingLookupWithRouterCatalog(await modelPricingLookup(credentials.model_configs), credentials);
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
      routerId,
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
    const usageContext = usageContextFor({ billable, credentials, routerId, selectedModel: decision.selectedModel, keySource });
    const selectedApiKey = providerKeyForSelectedModel({ selectedModel: decision.selectedModel, credentials });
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
        sessionId: conversationId,
      });
      return new Response(
        sseStream({
          id: requestId,
          model: decision.selectedModel,
          routing: decision,
          events,
          conversationId,
          onFinal: (finalMessage, errored) => {
            activeReporter.reportProviderOutcome({
              message: finalMessage,
              errored,
              providerLatencyMs: Date.now() - providerStartedMs,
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
            "Content-Type": "text/event-stream",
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
      sessionId: conversationId,
    });
    const providerLatencyMs = Date.now() - providerStartedMs;
    if (message.stopReason === "error" || message.stopReason === "aborted") {
      activeReporter.reportProviderOutcome({ message, providerLatencyMs });
      throw new HttpError(502, providerErrorMessage(message), "provider_execution_failed");
    }
    const responseBody = chatCompletionResponse({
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

function pricingLookupWithRouterCatalog(registryLookup: PricingLookup, credentials: ResolvedRouter): PricingLookup {
  return (model: string): ModelPricing | null => registryLookup(model) ?? modelPricingOverride(credentials, model);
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
  // The persisted router catalog only stores input/output rates. If the pi-ai
  // registry does not know this model, treat cached prompt buckets as normal
  // input tokens instead of accidentally making cache reads/writes free.
  return { input: price.input, output: price.output, cacheRead: price.input, cacheWrite: price.input };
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

import type { ChatCompletionRequest } from "@dari/router-core";

import {
  buildRoutingContext,
  derivePrefixLookupHashes,
  type RoutingContext,
} from "../context/routing_context";
import { resolveArgs } from "../http/auth";
import { interactionToChatCompletions } from "../protocol/output/chat_completions_request";
import type { InteractionRequest } from "../interaction/types";
import { resolveRouter } from "../strategies/routing";
import { RequestReporter } from "../telemetry/report";
import type { ResolvedRouter } from "../types";
import type { RoutedRuntimeReporter } from "./runtime_reporter";
import type { RoutedProtocol } from "./routed_protocol";

export type PreparedRoutedCompletion = {
  requestId: string;
  routerId: string;
  interaction: InteractionRequest;
  payload: ChatCompletionRequest;
  protocol: RoutedProtocol;
  credentials: ResolvedRouter;
  billable: boolean;
  routing: RoutingContext;
  reporter: RoutedRuntimeReporter;
};

export async function prepareRoutedCompletion(args: {
  routerId: string;
  apiKey: string;
  interaction: InteractionRequest;
  protocol: RoutedProtocol;
  receivedAt: Date;
  startedMs: number;
  requestId: string;
  clientRequestId: string | null;
}): Promise<PreparedRoutedCompletion> {
  const payload = interactionToChatCompletions(args.interaction);
  const resolveRequest = resolveArgs({ routerId: args.routerId, apiKey: args.apiKey });
  const credentials = await resolveRouter({
    ...resolveRequest,
    prefixHashes: derivePrefixLookupHashes(args.routerId, args.interaction),
  });
  // Agent-session traffic authenticates with a scoped runtime token and is
  // billed by the session worker. Direct API-key traffic can bill org credits.
  const billable = resolveRequest.organizationId === undefined;
  const routing = await buildRoutingContext({
    routerId: args.routerId,
    interaction: args.interaction,
    payload,
    credentials,
  });
  const candidateResolution = routing.candidateResolution;
  const reporter = new RequestReporter({
    requestId: args.requestId,
    clientRequestId: args.clientRequestId,
    credentials,
    routerId: args.routerId,
    payload,
    interaction: args.interaction,
    blockDepth: routing.blockDepth,
    zdr: routing.zdr,
    strategy: candidateResolution.strategy,
    receivedAt: args.receivedAt,
    startedMs: args.startedMs,
    conversationId: routing.conversationId,
    hits: routing.hits,
    costEstimates: routing.reportingCostEstimates,
    pruning: candidateResolution.pruning,
    pricing: routing.pricing,
    chainByModel: routing.prefix.chainByModel,
    targetByModel: routing.prefix.targetByModel,
    fingerprints: routing.prefix.fingerprints,
  });

  return {
    requestId: args.requestId,
    routerId: args.routerId,
    interaction: args.interaction,
    payload,
    protocol: args.protocol,
    credentials,
    billable,
    routing,
    reporter,
  };
}

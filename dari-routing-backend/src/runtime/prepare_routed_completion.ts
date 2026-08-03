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
import type { ClientHarness, ResolvedRouter } from "../types";
import type { RoutedRuntimeReporter } from "./runtime_reporter";
import type { RoutedProtocol } from "./routed_protocol";
import {
  scopedHarnessConversationId,
  type HarnessConversationIdentity,
} from "./harness_conversation_identity";

export type PreparedRoutedCompletion = {
  requestId: string;
  routerId: string;
  receivedAt: Date;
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
  clientHarness?: ClientHarness;
  harnessConversationIdentity?: HarnessConversationIdentity;
}): Promise<PreparedRoutedCompletion> {
  const payload = interactionToChatCompletions(args.interaction);
  const resolveRequest = resolveArgs({ routerId: args.routerId, apiKey: args.apiKey });
  // Direct /v1 callers are authenticated by API key, so their canonical
  // organization router is not known until this resolve completes. Fingerprint
  // the stable public alias here; prefix lookup remains tenant-safe because the
  // control plane scopes every hash query to the resolved canonical router row.
  const prefixFingerprintRouterId = args.routerId;
  const credentials = await resolveRouter({
    ...resolveRequest,
    prefixHashes: derivePrefixLookupHashes(prefixFingerprintRouterId, args.interaction),
    clientHarness: args.clientHarness,
  });
  const canonicalRouterId = credentials.router_id;
  const harnessConversationId = args.harnessConversationIdentity === undefined
    ? undefined
    : scopedHarnessConversationId({
        identity: args.harnessConversationIdentity,
        sourceProtocol: args.interaction.sourceProtocol,
        scope: {
          organizationId: credentials.organization_id,
          routerId: credentials.router_id,
          apiKeyId: credentials.api_key_id,
          attributedUserId: credentials.attributed_user_id,
        },
      });
  // Agent-session traffic authenticates with a scoped runtime token and is
  // billed by the session worker. Direct API-key traffic can bill org credits.
  const billable = resolveRequest.organizationId === undefined;
  const routing = await buildRoutingContext({
    routerId: prefixFingerprintRouterId,
    interaction: args.interaction,
    payload,
    credentials,
    explicitConversationId: harnessConversationId,
    receivedAt: args.receivedAt,
  });
  const candidateResolution = routing.candidateResolution;
  const reporter = new RequestReporter({
    requestId: args.requestId,
    clientRequestId: args.clientRequestId,
    credentials,
    routerId: canonicalRouterId,
    payload,
    interaction: args.interaction,
    blockDepth: routing.blockDepth,
    zdr: routing.zdr,
    strategy: candidateResolution.strategy,
    receivedAt: args.receivedAt,
    startedMs: args.startedMs,
    conversationId: routing.conversationId,
    identityMatchDepth: routing.identityMatchDepth,
    identityHit: routing.identityHit,
    hits: routing.hits,
    costEstimates: routing.reportingCostEstimates,
    pruning: candidateResolution.pruning,
    pricing: routing.pricing,
    chainByModel: routing.prefix.chainByModel,
    looseChain: routing.prefix.looseChain,
    targetByModel: routing.prefix.targetByModel,
    fingerprints: routing.prefix.fingerprints,
  });

  return {
    requestId: args.requestId,
    routerId: canonicalRouterId,
    receivedAt: args.receivedAt,
    interaction: args.interaction,
    payload,
    protocol: args.protocol,
    credentials,
    billable,
    routing,
    reporter,
  };
}

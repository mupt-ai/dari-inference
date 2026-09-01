import type { CandidatePruningAudit } from "@mupt-ai/dari-router/policy-engine";

import {
  buildRoutingContext,
  derivePrefixLookupHashes,
  type ImageCapabilityPrunedModel,
  type RoutingContext,
} from "../context/routing_context";
import { resolveArgs } from "../http/auth";
import type { InteractionRequest } from "../interaction/types";
import { resolveRouter } from "../strategies/routing";
import { RequestReporter, type ReportedCandidatePruning } from "../telemetry/report";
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
  protocol: RoutedProtocol;
  credentials: ResolvedRouter;
  billable: boolean;
  harnessConversationIdentity?: HarnessConversationIdentity;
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
  const resolveRequest = resolveArgs({ routerId: args.routerId, apiKey: args.apiKey });
  // Direct /v1 callers are authenticated by API key, so their canonical
  // organization router is not known until this resolve completes. Fingerprint
  // the stable public alias here; prefix lookup remains tenant-safe because the
  // control plane scopes every hash query to the resolved canonical router row.
  const prefixFingerprintRouterId = args.routerId;
  const prefixHashes = derivePrefixLookupHashes(
    prefixFingerprintRouterId,
    args.interaction,
  );
  let credentials = await resolveRouter({
    ...resolveRequest,
    prefixHashes,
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
        requestInstanceId:
          args.interaction.requestPurpose === "security_check" ||
            args.interaction.requestPurpose === "memory_extraction"
            ? args.requestId
            : undefined,
      });
  if (
    harnessConversationId !== undefined &&
    !(credentials.prefix_hits ?? []).some(
      (hit) => hit.conversation_id === harnessConversationId,
    )
  ) {
    // Claude Code can change its declared tool set between turns, which changes
    // every content-derived prefix hash. Once authenticated, recover the same
    // trusted harness conversation directly instead of rerunning selection.
    credentials = await resolveRouter({
      ...resolveRequest,
      prefixHashes,
      conversationId: harnessConversationId,
      clientHarness: args.clientHarness,
    });
  }
  // Agent-session traffic authenticates with a scoped runtime token and is
  // billed by the session worker. Direct API-key traffic can bill org credits.
  const billable = resolveRequest.organizationId === undefined;
  const routing = await buildRoutingContext({
    routerId: prefixFingerprintRouterId,
    interaction: args.interaction,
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
    interaction: args.interaction,
    harnessConversationIdentity: args.harnessConversationIdentity,
    leaseDepth: routing.leaseDepth,
    providerBlockDepthFor: routing.providerBlockDepthFor,
    zdr: routing.zdr,
    strategy: candidateResolution.strategy,
    receivedAt: args.receivedAt,
    startedMs: args.startedMs,
    conversationId: routing.conversationId,
    identityMatchDepth: routing.identityMatchDepth,
    identityHit: routing.identityHit,
    hits: routing.hits,
    costEstimates: routing.reportingCostEstimates,
    pruning: reportedPruning(
      candidateResolution.pruning,
      routing.imageCapabilityPrunedModels,
    ),
    pricing: routing.pricing,
    chainByModel: routing.prefix.chainByModel,
    looseChain: routing.prefix.looseChain,
    targetsByModel: routing.targetsByModel,
    fingerprints: routing.prefix.fingerprints,
  });

  return {
    requestId: args.requestId,
    routerId: canonicalRouterId,
    receivedAt: args.receivedAt,
    interaction: args.interaction,
    protocol: args.protocol,
    credentials,
    billable,
    harnessConversationIdentity: args.harnessConversationIdentity,
    routing,
    reporter,
  };
}

// Core's cache-aware pruning audit, extended with the context layer's image
// capability exclusions. The exclusions survive on their own when custom
// routing produced no core audit (missing config), so the error path keeps
// its candidate_pruning trail.
function reportedPruning(
  core: CandidatePruningAudit | null,
  imagePruned: ImageCapabilityPrunedModel[] | undefined,
): ReportedCandidatePruning | null {
  if (imagePruned === undefined) return core;
  const capability = { capability_pruned_models: imagePruned };
  return core === null ? capability : { ...core, ...capability };
}

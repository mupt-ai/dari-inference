import type { CandidatePruningAudit } from "@mupt-ai/dari-router/policy-engine";

import { interactionConversationPrefix } from "../context/interaction_fingerprint";
import {
  buildRoutingContext,
  derivePrefixLookupHashes,
  type ImageCapabilityPrunedModel,
  type RoutingContext,
} from "../context/routing_context";
import type { InteractionRequest } from "../interaction/types";
import { resolveRouter } from "../strategies/routing";
import { RequestReporter, type ReportedCandidatePruning } from "../telemetry/report";
import {
  admissionStampFrom,
  RoutingBillingFinalization,
} from "../telemetry/billing_finalization";
import type { ClientHarness, ResolvedRouter } from "../types";
import type { RoutedRuntimeReporter } from "./runtime_reporter";
import type { RoutedProtocol } from "./routed_protocol";
import {
  scopedHarnessConversationId,
  scopedHarnessSessionId,
  type HarnessConversationIdentity,
} from "./harness_identity";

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
  const resolveRequest = { routerId: args.routerId, apiKey: args.apiKey };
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
    admission: {
      requestId: args.requestId,
      kind: "routed_inference",
    },
  });
  const admission = admissionStampFrom(credentials);
  const canonicalRouterId = credentials.router_id;
  const organizationId = credentials.organization_id;
  const billingFinalization = new RoutingBillingFinalization({
    requestId: args.requestId,
    organizationId,
    admission,
  });
  try {
    const harnessScope = {
      organizationId: credentials.organization_id,
      routerId: credentials.router_id,
      apiKeyId: credentials.api_key_id,
      attributedUserId: credentials.attributed_user_id,
    };
    const agentSessionId = args.harnessConversationIdentity === undefined
      ? undefined
      : scopedHarnessSessionId({
          identity: args.harnessConversationIdentity,
          sourceProtocol: args.interaction.sourceProtocol,
          scope: harnessScope,
        });
    const harnessConversationId = args.harnessConversationIdentity === undefined
      ? undefined
      : scopedHarnessConversationId({
          identity: args.harnessConversationIdentity,
          sourceProtocol: args.interaction.sourceProtocol,
          scope: harnessScope,
          conversationPrefix: interactionConversationPrefix(args.interaction),
        });
    if (harnessConversationId !== undefined) {
      // Hash matches may contain only older history after a client rewrites its
      // tail. Always resolve the trusted conversation too so lease recovery sees
      // its latest serving row, not just whichever old prefixes still match.
      // Unrelated work under the same harness session has a different id.
      const conversationCredentials = await resolveRouter({
        ...resolveRequest,
        prefixHashes,
        conversationId: harnessConversationId,
        clientHarness: args.clientHarness,
      });
      if (
        conversationCredentials.organization_id !== organizationId ||
        conversationCredentials.router_id !== canonicalRouterId
      ) {
        throw new Error("Repeated router resolution changed request ownership.");
      }
      // This lookup is deliberately read-only: re-admitting could return a
      // different policy stamp. Preserve every gate decided by admission while
      // accepting only recovered conversation and prefix data.
      credentials = {
        ...conversationCredentials,
        credit_exhausted: credentials.credit_exhausted,
        org_credits_exhausted: credentials.org_credits_exhausted,
        billing_policy_version: credentials.billing_policy_version,
        admitted_at: credentials.admitted_at,
      };
    }
    const billable = true;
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
      agentSessionId,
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
      admission,
      billingFinalization,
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
  } catch (error) {
    await billingFinalization
      .freeze("provider_failed", [], null)
      .persistBestEffort();
    throw error;
  }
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

import {
  routingCandidateKey,
  type CandidateCostEstimate,
  type RoutingDecision,
} from "@mupt-ai/dari-router/policy-engine";

import type { RoutedDecision } from "../../strategies/route_decision";
import type { InteractionRequestPurpose } from "../../interaction/types";
import type { PreparedRoutedCompletion } from "../prepare_routed_completion";
import { leaseFallbackDecision } from "../routing_lease.js";

/* Claude Code background calls whose answer is a short verdict or a title, not
   work the user reads — classified at ingress by claudeCodeRequestPurpose.
   Selecting for them costs a policy round-trip nobody benefits from, and auto
   mode emits a steady stream of them. They are already fenced off from shared
   lease identities, so without this every single one would reach the selector. */
const AUXILIARY_PURPOSES = new Set<InteractionRequestPurpose>([
  "security_check",
  "conversation_title",
]);

// Runs ahead of the lease ladder, so an auxiliary turn neither consumes nor
// creates a lease — the conversation's own countdown is untouched by it. Like
// every other skip-selector path, billable traffic reselects when credits are
// exhausted so a pinned managed model cannot hide an available user-owned key.
export function auxiliaryDecision(
  prepared: PreparedRoutedCompletion,
): RoutedDecision | null {
  const purpose = prepared.interaction.requestPurpose;
  if (purpose === undefined || !AUXILIARY_PURPOSES.has(purpose)) return null;
  if (prepared.billable && prepared.credentials.credit_exhausted) return null;

  const cheapest = cheapestCandidate(prepared);
  if (!cheapest) return null;

  const decision: RoutingDecision = {
    selectedModel: cheapest.model,
    reasoningEffort: cheapest.reasoning_effort,
    reason: `Claude Code ${purpose} request served by the router's cheapest model without selection.`,
  };
  const fallbackDecision = leaseFallbackDecision({
    candidates: prepared.routing.candidateResolution.candidates,
    decision,
    credentials: prepared.credentials,
  });
  if (fallbackDecision) prepared.reporter.attachFallbackDecision(fallbackDecision);
  return fallbackDecision ? { decision, fallbackDecision } : { decision };
}

/* Ranked on estimated input cost: these requests carry a whole transcript in
   and a sentence out, so the prompt dominates. Estimates cover the configured
   roster, so they are narrowed to the candidates pruning actually left
   routable. Unpriced candidates are not comparable — when none of the routable
   ones has pricing, the caller falls through to ordinary selection rather than
   pinning an arbitrary model. */
function cheapestCandidate(
  prepared: PreparedRoutedCompletion,
): CandidateCostEstimate | null {
  const routable = new Set(
    prepared.routing.candidateResolution.candidates.map(routingCandidateKey),
  );
  let cheapest: CandidateCostEstimate | null = null;
  for (const estimate of prepared.routing.candidateResolution.costEstimates) {
    if (!estimate.pricing_known || estimate.est_input_cost_usd === null) continue;
    if (
      !routable.has(
        routingCandidateKey({
          model: estimate.model,
          reasoningEffort: estimate.reasoning_effort,
        }),
      )
    ) {
      continue;
    }
    if (cheapest === null || cheaperThan(estimate, cheapest)) cheapest = estimate;
  }
  return cheapest;
}

function cheaperThan(
  candidate: CandidateCostEstimate,
  incumbent: CandidateCostEstimate,
): boolean {
  const candidateInput = candidate.est_input_cost_usd ?? Infinity;
  const incumbentInput = incumbent.est_input_cost_usd ?? Infinity;
  if (candidateInput !== incumbentInput) return candidateInput < incumbentInput;
  return (candidate.output_cost_per_mtok ?? Infinity)
    < (incumbent.output_cost_per_mtok ?? Infinity);
}

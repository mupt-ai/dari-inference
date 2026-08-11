import {
  providerForModel,
  type RoutingCandidate,
  type RoutingDecision,
} from "@mupt-ai/dari-router/policy-engine";

export function deriveFallbackDecision(args: {
  candidates: RoutingCandidate[];
  selected: RoutingCandidate;
  enabled?: boolean;
  requiresDifferentProvider?: boolean;
}): RoutingDecision | undefined {
  if (!args.enabled) return undefined;
  const selectedProvider = providerForModel(args.selected.model);
  const fallback = args.candidates.find(
    (candidate) =>
      candidate.model !== args.selected.model &&
      (!args.requiresDifferentProvider ||
        providerForModel(candidate.model) !== selectedProvider),
  );
  return fallback
    ? {
        selectedModel: fallback.model,
        reasoningEffort: fallback.reasoningEffort,
        reason: "Runtime-selected fallback for the routed primary decision.",
      }
    : undefined;
}

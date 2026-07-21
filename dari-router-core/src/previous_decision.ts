import {
  isReasoningEffort,
  routingCandidateKey,
  type PreviousDecision,
  type RouterPrefixHit,
  type RoutingCandidate,
} from "./types.js";

// A previous decision only carries over when its exact model/thinking-level
// pair is still a candidate for this request.
export function compatiblePreviousDecision(
  previousDecision: PreviousDecision | undefined,
  candidates: RoutingCandidate[],
): PreviousDecision | undefined {
  if (previousDecision === undefined) return undefined;
  const previousKey = routingCandidateKey(previousDecision);
  return candidates.some((candidate) => routingCandidateKey(candidate) === previousKey)
    ? previousDecision
    : undefined;
}

// Reconstructs the previous decision from the deepest warm-prefix entry: the
// stored next-turn recommendation when it is still a candidate, otherwise the
// serving pair. `zdr` (zero data retention) blanks stored reasons.
export function previousDecisionFromHit(
  entry: RouterPrefixHit,
  candidates: RoutingCandidate[],
  zdr: boolean,
): PreviousDecision | undefined {
  const candidateKeys = new Set(candidates.map(routingCandidateKey));
  const uniqueCandidateForModel = (model: string): RoutingCandidate | null => {
    const matching = candidates.filter((candidate) => candidate.model === model);
    return matching.length === 1 ? matching[0]! : null;
  };
  const nextEffort = entry.next_reasoning_effort;
  const storedNext = entry.next_model
    ? isReasoningEffort(nextEffort)
      ? { model: entry.next_model, reasoningEffort: nextEffort }
      : uniqueCandidateForModel(entry.next_model)
    : null;
  const serving = isReasoningEffort(entry.reasoning_bucket)
    ? { model: entry.model, reasoningEffort: entry.reasoning_bucket }
    : uniqueCandidateForModel(entry.model);
  const storedNextIsCandidate = Boolean(
    storedNext && candidateKeys.has(routingCandidateKey(storedNext)),
  );
  const selected = storedNext && storedNextIsCandidate
    ? storedNext
    : serving && candidateKeys.has(routingCandidateKey(serving))
      ? serving
      : null;
  if (!selected) return undefined;
  const storedNextWasRejected = Boolean(entry.next_model) && !storedNextIsCandidate;
  return {
    ...selected,
    reason: zdr || storedNextWasRejected ? "" : (entry.reason ?? ""),
  };
}

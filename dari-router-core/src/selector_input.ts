// Builds the selector input: candidate pairs, matched eval scores, cost
// estimates, the previous decision, and the (image-scrubbed) conversation.
// The system prompts live in prompts.ts.

import {
  isRecord,
  REASONING_EFFORTS,
  routingCandidateKey,
  type CandidateCostEstimate,
  type ChatMessage,
  type CustomRouterRule,
  type PreviousDecision,
  type ReasoningEffort,
  type RouterEval,
  type RouterEvalScore,
  type RoutingCandidate,
} from "./types.js";

const IMAGE_OMITTED_PLACEHOLDER = "<image omitted>";

type SelectorCandidate = {
  model: string;
  thinking_level: RoutingCandidate["reasoningEffort"];
};

type SelectorPreviousDecision = SelectorCandidate & { reason: string };

export type SelectorInput = {
  candidate_pairs: SelectorCandidate[];
  imported_evals: Array<Record<string, unknown>>;
  previous_decision: SelectorPreviousDecision | null;
  cost_estimates: CandidateCostEstimate[] | null;
  messages: ChatMessage[];
};

type SelectorCustomRule = Omit<CustomRouterRule, "thinking_level"> & {
  thinking_level: ReasoningEffort | null;
};

export type CustomSelectorInput = SelectorInput & {
  custom_rules: SelectorCustomRule[];
  default_target: {
    model: string;
    thinking_level: ReasoningEffort | null;
  } | null;
};

// Selector serialization must not include image bytes. The provider-facing
// request and prefix fingerprint still use the original content, while this
// stable placeholder preserves the selector's own prompt cache behavior.
export function selectorSafeMessages(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((message) => {
    if (!Array.isArray(message.content)) return message;
    return {
      ...message,
      content: message.content.map((part) =>
        isRecord(part) && part.type === "image_url"
          ? { type: "image_url", image_url: { url: IMAGE_OMITTED_PLACEHOLDER } }
          : part
      ),
    };
  });
}

export function buildSelectorInput(args: {
  candidates: RoutingCandidate[];
  evals: RouterEval[];
  previousDecision: PreviousDecision | null;
  costEstimates: CandidateCostEstimate[] | null;
  messages: ChatMessage[];
  customRules?: CustomRouterRule[];
  defaultTarget?: {
    model: string;
    thinkingLevel: ReasoningEffort | null;
  } | null;
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
  // When true, candidates with no exact-level and no generic "Any" score get a
  // linear interpolation between their two bracketing known levels instead of
  // an empty row. Off by default so existing routers keep measured-only scores.
  imputeEvalScores?: boolean;
}): SelectorInput | CustomSelectorInput {
  const input: SelectorInput = {
    candidate_pairs: args.candidates.map(({ model, reasoningEffort }) => ({
      model,
      thinking_level: reasoningEffort,
    })),
    imported_evals: formatImportedEvals(
      args.evals,
      args.candidates,
      args.imputeEvalScores ?? false,
    ),
    previous_decision: args.previousDecision
      ? {
          model: args.previousDecision.model,
          thinking_level: args.previousDecision.reasoningEffort,
          reason: args.previousDecision.reason,
        }
      : null,
    cost_estimates: args.costEstimates,
    messages: args.messages,
  };
  if (args.customRules !== undefined) {
    (input as CustomSelectorInput).custom_rules = args.customRules.map(
      (rule) => ({
        ...rule,
        thinking_level: rule.thinking_level ?? null,
      }),
    );
    (input as CustomSelectorInput).default_target = args.defaultTarget
      ? {
          model: args.defaultTarget.model,
          thinking_level: args.defaultTarget.thinkingLevel,
        }
      : null;
  }
  return input;
}

function formatImportedEvals(
  evals: RouterEval[],
  candidates: RoutingCandidate[],
  imputeEvalScores: boolean,
): Array<Record<string, unknown>> {
  return evals.flatMap((evalCard) => {
    const scores = matchingEvalScores(
      evalCard.scores,
      candidates,
      imputeEvalScores,
    );
    if (scores.length === 0) return [];
    return [
      {
        id: evalCard.id,
        name: evalCard.name,
        description: evalCard.description ?? null,
        min_score: evalCard.min_score,
        max_score: evalCard.max_score,
        scores,
      },
    ];
  });
}

function matchingEvalScores(
  scores: RouterEvalScore[],
  candidates: RoutingCandidate[],
  imputeEvalScores: boolean,
): Array<Record<string, unknown>> {
  const uniqueCandidates = new Map(
    candidates.map((candidate) => [routingCandidateKey(candidate), candidate]),
  );
  return [...uniqueCandidates.values()].flatMap((candidate) => {
    const modelScores = scores.filter(
      (score) => score.model_id === candidate.model,
    );
    const exact = modelScores.find(
      (score) => score.thinking_level === candidate.reasoningEffort,
    );
    const generic = modelScores.find((score) => score.thinking_level == null);
    const match = exact ?? generic;
    if (match) {
      return [
        {
          model_id: candidate.model,
          thinking_level: candidate.reasoningEffort,
          score: match.score,
          ...normalizedScore(match.score, scores),
          notes: match.notes ?? null,
        },
      ];
    }
    if (!imputeEvalScores) return [];
    const imputed = interpolatedScore(candidate, modelScores);
    if (imputed === null) return [];
    return [
      {
        model_id: candidate.model,
        thinking_level: candidate.reasoningEffort,
        score: imputed,
        ...normalizedScore(imputed, scores),
        notes: null,
        imputed: true,
      },
    ];
  });
}

// Linear interpolation between the two per-level scores that bracket the
// requested thinking level. A single known level (or zero) is not enough to
// pin a line, so we only interpolate when the candidate has scores on both
// sides of the requested level; one-sided cases stay empty.
function interpolatedScore(
  candidate: RoutingCandidate,
  modelScores: RouterEvalScore[],
): number | null {
  const requestedIndex = REASONING_EFFORTS.indexOf(candidate.reasoningEffort);
  if (requestedIndex < 0) return null;

  let below: { index: number; score: number } | null = null;
  let above: { index: number; score: number } | null = null;
  for (const entry of modelScores) {
    if (entry.thinking_level == null) continue;
    const index = REASONING_EFFORTS.indexOf(entry.thinking_level);
    if (index < 0) continue;
    if (index < requestedIndex && (below === null || index > below.index)) {
      below = { index, score: entry.score };
    } else if (
      index > requestedIndex &&
      (above === null || index < above.index)
    ) {
      above = { index, score: entry.score };
    }
  }
  if (below === null || above === null) return null;

  const ratio =
    (requestedIndex - below.index) / (above.index - below.index);
  return round2(below.score + (above.score - below.score) * ratio);
}

// Positions a candidate's score against every model on the scorecard, not just
// the candidates that survived pruning. Candidate-relative normalization would
// move with the pruned set (with two candidates a z-score is always +/-1), so
// the selector would read pure ordering as if it carried magnitude.
function normalizedScore(
  score: number,
  population: RouterEvalScore[],
): { rank: number; rank_total: number; z_score: number } {
  const values = population.map((entry) => entry.score);
  const mean = values.reduce((total, value) => total + value, 0) / values.length;
  const variance =
    values.reduce((total, value) => total + (value - mean) ** 2, 0) /
    values.length;
  const stdDev = Math.sqrt(variance);
  return {
    // Competition ranking, best score first; tied scores share the low rank.
    rank: 1 + values.filter((value) => value > score).length,
    rank_total: values.length,
    z_score: stdDev === 0 ? 0 : round2((score - mean) / stdDev),
  };
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

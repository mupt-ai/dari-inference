import {
  createThinkingLevelRatios,
  resolveRouterEvalScore,
} from "@mupt-ai/dari-router/eval-score-imputation";
import {
  REASONING_EFFORTS,
  type ReasoningEffort,
} from "@mupt-ai/dari-router/policy-engine";

import type {
  ProductionRoutingCandidate,
  ProductionRoutingExperiment,
} from "../routing/productionRouting.js";
import type { JsonObject } from "../types.js";
import {
  isUsableEvalCatalogCard,
  type PublicEvalCatalogCard,
} from "./evalPermutation.js";

export const DEFAULT_MINIMUM_CANDIDATE_EVAL_SCORE_COUNT = 7;

export interface GrpoCandidateEvalCoverage extends JsonObject {
  model: string;
  reasoningEffort: string;
  scoredUsableCardCount: number;
  usableCardCount: number;
  coverageFraction: number;
  eligible: boolean;
}

export interface GrpoCandidateCoverageAudit extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_candidate_eval_coverage_audit";
  eligibilityRule: "at_least_minimum_scored_usable_cards";
  minimumScoreCount: number;
  catalogCardCount: number;
  usableCardCount: number;
  candidates: GrpoCandidateEvalCoverage[];
  eligibleCandidates: ProductionRoutingCandidate[];
}

export function auditCandidateEvalCoverage(args: {
  cards: readonly PublicEvalCatalogCard[];
  candidates: readonly ProductionRoutingCandidate[];
  minimumScoreCount?: number;
  // Coverage uses the same exact/generic/imputed resolver as the selector, so
  // a candidate counts only when imputation actually produces an in-range row.
  imputeEvalScores?: boolean;
}): GrpoCandidateCoverageAudit {
  const minimumScoreCount =
    args.minimumScoreCount ?? DEFAULT_MINIMUM_CANDIDATE_EVAL_SCORE_COUNT;
  if (!Number.isInteger(minimumScoreCount) || minimumScoreCount < 1) {
    throw new Error("Candidate eval score threshold must be a positive integer");
  }

  const usableCards = args.cards.filter(isUsableEvalCatalogCard);
  if (usableCards.length === 0) {
    throw new Error("Candidate eval coverage requires at least one usable public eval card");
  }
  assertUniqueCandidates(args.candidates);
  const imputeEvalScores = args.imputeEvalScores ?? false;
  const thinkingLevelRatios = createThinkingLevelRatios(usableCards);

  const candidates = args.candidates.map((candidate) => {
    const thinkingLevel = reasoningEffort(candidate);
    const scoredUsableCardCount = usableCards.filter(
      (card) =>
        resolveRouterEvalScore({
          scores: card.scores,
          modelId: candidate.model,
          thinkingLevel,
          minScore: card.min_score,
          maxScore: card.max_score,
          impute: imputeEvalScores,
          ratios: thinkingLevelRatios,
        }) !== null,
    ).length;
    const coverageFraction = scoredUsableCardCount / usableCards.length;
    return {
      model: candidate.model,
      reasoningEffort: candidate.reasoningEffort,
      scoredUsableCardCount,
      usableCardCount: usableCards.length,
      coverageFraction,
      eligible: scoredUsableCardCount >= minimumScoreCount,
    } satisfies GrpoCandidateEvalCoverage;
  });

  return {
    schemaVersion: 1,
    kind: "grpo_candidate_eval_coverage_audit",
    eligibilityRule: "at_least_minimum_scored_usable_cards",
    minimumScoreCount,
    catalogCardCount: args.cards.length,
    usableCardCount: usableCards.length,
    candidates,
    eligibleCandidates: candidates.flatMap((candidate) =>
      candidate.eligible
        ? [{ model: candidate.model, reasoningEffort: candidate.reasoningEffort }]
        : []
    ),
  };
}

export function requireEligibleCandidates(
  audit: GrpoCandidateCoverageAudit,
): ProductionRoutingCandidate[] {
  if (audit.eligibleCandidates.length < 2) {
    throw new Error(
      "GRPO requires at least two candidates with public-eval score coverage " +
        `on at least ${audit.minimumScoreCount} usable cards; got ` +
        `${audit.eligibleCandidates.length} of ${audit.candidates.length}`,
    );
  }
  return audit.eligibleCandidates;
}

export function constrainProductionRoutingExperiment(
  experiment: ProductionRoutingExperiment,
  candidates: readonly ProductionRoutingCandidate[],
): ProductionRoutingExperiment {
  const fixedCandidates = candidates.map((candidate) => ({ ...candidate }));
  return {
    ...experiment,
    buildRoutingState: async (args) =>
      await experiment.buildRoutingState({ ...args, candidates: fixedCandidates }),
    runRoutedChatCompletion: async (args) =>
      await experiment.runRoutedChatCompletion({ ...args, candidates: fixedCandidates }),
  };
}

function reasoningEffort(
  candidate: ProductionRoutingCandidate,
): ReasoningEffort {
  if (!REASONING_EFFORTS.includes(candidate.reasoningEffort as ReasoningEffort)) {
    throw new Error(
      `Candidate ${candidate.model} has invalid reasoning effort ${candidate.reasoningEffort}`,
    );
  }
  return candidate.reasoningEffort as ReasoningEffort;
}

function candidateKey(candidate: ProductionRoutingCandidate): string {
  return `${candidate.model}\u0000${candidate.reasoningEffort}`;
}

function assertUniqueCandidates(
  candidates: readonly ProductionRoutingCandidate[],
): void {
  const keys = new Set<string>();
  for (const candidate of candidates) {
    if (candidate.model.length === 0 || candidate.reasoningEffort.length === 0) {
      throw new Error("Candidate eval coverage identities must be non-empty strings");
    }
    const key = candidateKey(candidate);
    if (keys.has(key)) {
      throw new Error(
        `Candidate eval coverage received duplicate candidate ${candidate.model}/${candidate.reasoningEffort}`,
      );
    }
    keys.add(key);
  }
}

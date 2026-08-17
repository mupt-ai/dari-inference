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
  // When the router imputes eval scores, any measured row for the candidate's
  // model makes the card scorable for every thinking level: pairwise-ratio
  // imputation transfers across levels within a model on the same card, so
  // exact-level counting would wrongly disqualify imputed-only candidates.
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

  const candidates = args.candidates.map((candidate) => {
    const scoredUsableCardCount = usableCards.filter((card) =>
      hasMatchingScore(card, candidate, args.imputeEvalScores ?? false)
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

function hasMatchingScore(
  card: PublicEvalCatalogCard,
  candidate: ProductionRoutingCandidate,
  imputeEvalScores: boolean,
): boolean {
  const modelScores = card.scores.filter((score) => score.model_id === candidate.model);
  if (imputeEvalScores) return modelScores.length > 0;
  return (
    modelScores.some((score) => score.thinking_level === candidate.reasoningEffort) ||
    modelScores.some((score) => score.thinking_level === null)
  );
}

function assertUniqueCandidates(
  candidates: readonly ProductionRoutingCandidate[],
): void {
  const keys = new Set<string>();
  for (const candidate of candidates) {
    if (candidate.model.length === 0 || candidate.reasoningEffort.length === 0) {
      throw new Error("Candidate eval coverage identities must be non-empty strings");
    }
    const key = `${candidate.model}\u0000${candidate.reasoningEffort}`;
    if (keys.has(key)) {
      throw new Error(
        `Candidate eval coverage received duplicate candidate ${candidate.model}/${candidate.reasoningEffort}`,
      );
    }
    keys.add(key);
  }
}

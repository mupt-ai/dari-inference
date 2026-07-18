import { CHARS_PER_TOKEN } from "../context/cost";
import { providerForModel } from "../models/ids";
import {
  routingCandidateKey,
  type CandidateCostEstimate,
  type ChatCompletionRequest,
  type ChatMessage,
  type HeuristicRouterConfig,
  type RouterEval,
  type RouterEvalScore,
  type RouterModelPrice,
  type RoutingCandidate,
  type RoutingDecision,
} from "../types";

// Deterministic weighted scoring over normalized eval scores and estimated
// request cost. Every model/thinking-level pair is scored independently.
const DEFAULT_OUTPUT_TOKEN_BUDGET = 1024;

export function selectModelHeuristic(args: {
  request: ChatCompletionRequest;
  candidates: RoutingCandidate[];
  evals: RouterEval[];
  config: HeuristicRouterConfig;
  modelPrices: Record<string, RouterModelPrice>;
  costEstimates?: CandidateCostEstimate[];
}): RoutingDecision {
  return rankModelsHeuristic(args).decision;
}

export function rankModelsHeuristic(args: {
  request: ChatCompletionRequest;
  candidates: RoutingCandidate[];
  evals: RouterEval[];
  config: HeuristicRouterConfig;
  modelPrices: Record<string, RouterModelPrice>;
  costEstimates?: CandidateCostEstimate[];
  fallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
}): {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
} {
  const [performanceWeight, priceWeight] = normalizedPair(
    args.config.performance_weight,
    args.config.price_weight,
  );
  const inputTokens = estimateInputTokens(args.request);
  const outputTokens = outputTokenBudget(args.request);
  const performanceScores = performanceScoresByCandidate(
    args.candidates,
    args.evals,
    args.config.eval_weights ?? {},
  );
  const priceScores = priceScoresByCandidate({
    candidates: args.candidates,
    modelPrices: args.modelPrices,
    costEstimates: args.costEstimates,
    inputTokens,
    outputTokens,
  });

  const ranked = args.candidates.map((candidate, index) => {
    const key = routingCandidateKey(candidate);
    const total =
      performanceWeight * (performanceScores.get(key) ?? 0) +
      priceWeight * (priceScores.get(key) ?? 0);
    return {
      candidate,
      index,
      total,
      performance: performanceScores.get(key) ?? 0,
      price: priceScores.get(key) ?? 0,
    };
  }).sort((left, right) => right.total - left.total || left.index - right.index);
  const primary = ranked[0];
  const fallback = args.fallbackEnabled
    ? ranked.find((item) =>
        item.candidate.model !== primary.candidate.model &&
        (!args.fallbackRequiresDifferentProvider ||
          providerForModel(item.candidate.model) !==
            providerForModel(primary.candidate.model))
      )
    : undefined;
  return {
    decision: heuristicDecision(primary, "selected", {
      inputTokens,
      performanceWeight,
      priceWeight,
    }),
    ...(fallback
      ? {
          fallbackDecision: heuristicDecision(fallback, "ranked as fallback", {
            inputTokens,
            performanceWeight,
            priceWeight,
          }),
        }
      : {}),
  };
}

function heuristicDecision(
  ranked: {
    candidate: RoutingCandidate;
    total: number;
    performance: number;
    price: number;
  },
  disposition: string,
  weights: {
    inputTokens: number;
    performanceWeight: number;
    priceWeight: number;
  },
): RoutingDecision {
  return {
    selectedModel: ranked.candidate.model,
    reasoningEffort: ranked.candidate.reasoningEffort,
    reason: [
      `Heuristic routing ${disposition} ${ranked.candidate.model}/${ranked.candidate.reasoningEffort}`,
      ` with weighted score ${ranked.total.toFixed(3)}`,
      ` (performance ${ranked.performance.toFixed(3)} x ${weights.performanceWeight.toFixed(2)},`,
      ` price ${ranked.price.toFixed(3)} x ${weights.priceWeight.toFixed(2)};`,
      ` request cost estimated from ${weights.inputTokens} input tokens counted at request time).`,
    ].join(""),
  };
}

// Counts input tokens from message text, tool calls, and tool definitions.
export function estimateInputTokens(request: ChatCompletionRequest): number {
  let chars = 0;
  for (const message of request.messages ?? []) {
    chars += contentChars(message.content);
    if (message.tool_calls) chars += JSON.stringify(message.tool_calls).length;
  }
  if (request.tools) chars += JSON.stringify(request.tools).length;
  return Math.max(1, Math.ceil(chars / CHARS_PER_TOKEN));
}

function contentChars(content: ChatMessage["content"]): number {
  if (typeof content === "string") return content.length;
  if (!Array.isArray(content)) return 0;
  let chars = 0;
  for (const part of content) {
    if (typeof part.text === "string") chars += part.text.length;
  }
  return chars;
}

function outputTokenBudget(request: ChatCompletionRequest): number {
  const budget = request.max_tokens ?? request.max_completion_tokens;
  return typeof budget === "number" && Number.isFinite(budget) && budget > 0
    ? budget
    : DEFAULT_OUTPUT_TOKEN_BUDGET;
}

function performanceScoresByCandidate(
  candidates: RoutingCandidate[],
  evals: RouterEval[],
  evalWeights: Record<string, number>,
): Map<string, number> {
  const weightedEvals: Array<{ card: RouterEval; weight: number }> = [];
  for (const card of evals) {
    const weight = sanitizeWeight(evalWeights[card.id]);
    if (weight <= 0 || !(card.max_score > card.min_score)) continue;
    weightedEvals.push({ card, weight });
  }
  const totalWeight = weightedEvals.reduce((sum, item) => sum + item.weight, 0);

  const scores = new Map<string, number>();
  for (const candidate of candidates) {
    const key = routingCandidateKey(candidate);
    if (totalWeight <= 0) {
      scores.set(key, 0);
      continue;
    }
    let score = 0;
    for (const { card, weight } of weightedEvals) {
      score +=
        (weight / totalWeight) * normalizedEvalScore(card, candidate);
    }
    scores.set(key, score);
  }
  return scores;
}

function normalizedEvalScore(
  card: RouterEval,
  candidate: RoutingCandidate,
): number {
  const row = matchingEvalScore(card.scores, candidate);
  if (!row || typeof row.score !== "number" || !Number.isFinite(row.score)) {
    return 0;
  }
  const normalized =
    (row.score - card.min_score) / (card.max_score - card.min_score);
  return Math.min(1, Math.max(0, normalized));
}

function matchingEvalScore(
  scores: RouterEvalScore[],
  candidate: RoutingCandidate,
): RouterEvalScore | undefined {
  const modelScores = scores.filter(
    (score) => score.model_id === candidate.model,
  );
  const exact = modelScores.find(
    (score) => score.thinking_level === candidate.reasoningEffort,
  );
  return exact ?? modelScores.find((score) => score.thinking_level == null);
}

function priceScoresByCandidate(args: {
  candidates: RoutingCandidate[];
  modelPrices: Record<string, RouterModelPrice>;
  costEstimates?: CandidateCostEstimate[];
  inputTokens: number;
  outputTokens: number;
}): Map<string, number> {
  const estimatedCosts = new Map<string, number>();
  const costEstimates = new Map(
    args.costEstimates?.map((item) => [
      routingCandidateKey({
        model: item.model,
        reasoningEffort: item.reasoning_effort,
      }),
      item,
    ]),
  );
  const useCacheAwareEstimates = costEstimates.size > 0;
  for (const candidate of args.candidates) {
    const key = routingCandidateKey(candidate);
    if (useCacheAwareEstimates) {
      const estimate = costEstimates.get(key);
      const fixedTurnCost = estimate?.fixed_turn_cost_estimate?.total_cost_usd;
      if (isUsablePrice(fixedTurnCost)) {
        estimatedCosts.set(key, fixedTurnCost * 1_000_000);
      } else if (
        estimate &&
        isUsablePrice(estimate.est_input_cost_usd) &&
        isUsablePrice(estimate.output_cost_per_mtok)
      ) {
        estimatedCosts.set(
          key,
          estimate.est_input_cost_usd * 1_000_000 +
            args.outputTokens * estimate.output_cost_per_mtok,
        );
      }
      continue;
    }

    const price = args.modelPrices[candidate.model];
    if (!price || !isUsablePrice(price.input) || !isUsablePrice(price.output)) {
      continue;
    }
    estimatedCosts.set(
      key,
      args.inputTokens * price.input + args.outputTokens * price.output,
    );
  }

  const scores = new Map<string, number>();
  const known = [...estimatedCosts.values()];
  if (known.length === 0) {
    for (const candidate of args.candidates) {
      scores.set(routingCandidateKey(candidate), 0);
    }
    return scores;
  }
  const cheapest = Math.min(...known);
  const priciest = Math.max(...known);
  for (const candidate of args.candidates) {
    const key = routingCandidateKey(candidate);
    const cost = estimatedCosts.get(key);
    if (cost === undefined) {
      scores.set(key, 0);
      continue;
    }
    scores.set(
      key,
      priciest === cheapest ? 1 : (priciest - cost) / (priciest - cheapest),
    );
  }
  return scores;
}

function isUsablePrice(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function sanitizeWeight(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : 0;
}

function normalizedPair(first: number, second: number): [number, number] {
  const left = sanitizeWeight(first);
  const right = sanitizeWeight(second);
  const total = left + right;
  if (total <= 0) return [0.5, 0.5];
  return [left / total, right / total];
}

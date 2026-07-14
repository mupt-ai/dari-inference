import { CHARS_PER_TOKEN } from "../context/cost";
import type {
  CandidateCostEstimate,
  ChatCompletionRequest,
  ChatMessage,
  HeuristicRouterConfig,
  ReasoningEffort,
  RouterEval,
  RouterEvalScore,
  RouterModelPrice,
  RoutingDecision,
} from "../types";

// Deterministic weighted scoring over normalized eval scores and the estimated
// cost of this request. Server-supplied cache-aware candidate estimates drive
// price scores when available; standalone callers fall back to input tokens
// counted from the request. Candidates missing an eval score get 0 for that
// eval; candidates without a known price get a price score of 0 so unknown
// prices never look free.

// Output token budget assumed when the request does not cap completion tokens.
const DEFAULT_OUTPUT_TOKEN_BUDGET = 1024;

export function selectModelHeuristic(args: {
  request: ChatCompletionRequest;
  candidateModels: string[];
  evals: RouterEval[];
  config: HeuristicRouterConfig;
  modelPrices: Record<string, RouterModelPrice>;
  costEstimates?: CandidateCostEstimate[];
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>;
}): RoutingDecision {
  const [performanceWeight, priceWeight] = normalizedPair(args.config.performance_weight, args.config.price_weight);
  const inputTokens = estimateInputTokens(args.request);
  const outputTokens = outputTokenBudget(args.request);
  const performanceScores = performanceScoresByModel(
    args.candidateModels,
    args.evals,
    args.config.eval_weights ?? {},
    args.reasoningEffortByModel
  );
  const priceScores = priceScoresByModel({
    candidateModels: args.candidateModels,
    modelPrices: args.modelPrices,
    costEstimates: args.costEstimates,
    inputTokens,
    outputTokens,
  });

  let selectedModel = args.candidateModels[0];
  let bestTotal = -Infinity;
  for (const model of args.candidateModels) {
    const total = performanceWeight * (performanceScores.get(model) ?? 0) + priceWeight * (priceScores.get(model) ?? 0);
    if (total > bestTotal) {
      bestTotal = total;
      selectedModel = model;
    }
  }

  const performance = performanceScores.get(selectedModel) ?? 0;
  const price = priceScores.get(selectedModel) ?? 0;
  return {
    selectedModel,
    reason: [
      `Heuristic routing selected ${selectedModel} with weighted score ${bestTotal.toFixed(3)}`,
      ` (performance ${performance.toFixed(3)} x ${performanceWeight.toFixed(2)},`,
      ` price ${price.toFixed(3)} x ${priceWeight.toFixed(2)};`,
      ` request cost estimated from ${inputTokens} input tokens counted at request time).`,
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
  return typeof budget === "number" && Number.isFinite(budget) && budget > 0 ? budget : DEFAULT_OUTPUT_TOKEN_BUDGET;
}

function performanceScoresByModel(
  candidateModels: string[],
  evals: RouterEval[],
  evalWeights: Record<string, number>,
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>,
): Map<string, number> {
  const weightedEvals: Array<{ card: RouterEval; weight: number }> = [];
  for (const card of evals) {
    const weight = sanitizeWeight(evalWeights[card.id]);
    if (weight <= 0) continue;
    if (!(card.max_score > card.min_score)) continue;
    weightedEvals.push({ card, weight });
  }
  const totalWeight = weightedEvals.reduce((sum, item) => sum + item.weight, 0);

  const scores = new Map<string, number>();
  for (const model of candidateModels) {
    if (totalWeight <= 0) {
      scores.set(model, 0);
      continue;
    }
    let score = 0;
    for (const { card, weight } of weightedEvals) {
      score +=
        (weight / totalWeight) *
        normalizedEvalScore(card, model, reasoningEffortByModel);
    }
    scores.set(model, score);
  }
  return scores;
}

function normalizedEvalScore(
  card: RouterEval,
  model: string,
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>,
): number {
  const row = matchingEvalScore(card.scores, model, reasoningEffortByModel);
  if (!row || typeof row.score !== "number" || !Number.isFinite(row.score)) return 0;
  const normalized = (row.score - card.min_score) / (card.max_score - card.min_score);
  return Math.min(1, Math.max(0, normalized));
}

function matchingEvalScore(
  scores: RouterEvalScore[],
  model: string,
  reasoningEffortByModel?: ReadonlyMap<string, ReasoningEffort | undefined>,
): RouterEvalScore | undefined {
  const modelScores = scores.filter((score) => score.model_id === model);
  if (modelScores.length === 0) return undefined;
  const effectiveLevel = reasoningEffortByModel?.has(model)
    ? (reasoningEffortByModel.get(model) ?? "off")
    : null;
  const generic = modelScores.find((score) => score.thinking_level == null);
  if (effectiveLevel) {
    const exact = modelScores.find((score) => score.thinking_level === effectiveLevel);
    return exact ?? generic;
  }
  return generic ?? modelScores[0];
}

function priceScoresByModel(args: {
  candidateModels: string[];
  modelPrices: Record<string, RouterModelPrice>;
  costEstimates?: CandidateCostEstimate[];
  inputTokens: number;
  outputTokens: number;
}): Map<string, number> {
  const estimatedCosts = new Map<string, number>();
  const costEstimates = new Map(args.costEstimates?.map((item) => [item.model, item]));
  const useCacheAwareEstimates = costEstimates.size > 0;
  for (const model of args.candidateModels) {
    if (useCacheAwareEstimates) {
      const estimate = costEstimates.get(model);
      if (
        estimate &&
        isUsablePrice(estimate.est_input_cost_usd) &&
        isUsablePrice(estimate.output_cost_per_mtok)
      ) {
        estimatedCosts.set(
          model,
          estimate.est_input_cost_usd * 1_000_000 +
            args.outputTokens * estimate.output_cost_per_mtok,
        );
      }
      continue;
    }

    const price = args.modelPrices[model];
    if (!price || !isUsablePrice(price.input) || !isUsablePrice(price.output)) continue;
    estimatedCosts.set(model, args.inputTokens * price.input + args.outputTokens * price.output);
  }

  const scores = new Map<string, number>();
  const known = [...estimatedCosts.values()];
  if (known.length === 0) {
    for (const model of args.candidateModels) scores.set(model, 0);
    return scores;
  }
  const cheapest = Math.min(...known);
  const priciest = Math.max(...known);
  for (const model of args.candidateModels) {
    const cost = estimatedCosts.get(model);
    if (cost === undefined) {
      scores.set(model, 0);
      continue;
    }
    scores.set(model, priciest === cheapest ? 1 : (priciest - cost) / (priciest - cheapest));
  }
  return scores;
}

function isUsablePrice(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function sanitizeWeight(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : 0;
}

function normalizedPair(first: number, second: number): [number, number] {
  const left = sanitizeWeight(first);
  const right = sanitizeWeight(second);
  const total = left + right;
  if (total <= 0) return [0.5, 0.5];
  return [left / total, right / total];
}

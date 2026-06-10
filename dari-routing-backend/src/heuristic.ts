import type { ChatCompletionRequest, ChatMessage, HeuristicRouterConfig, RouterEval, RouterModelPrice, RoutingDecision } from "./types";

// Deterministic weighted scoring over normalized eval scores and the estimated
// cost of this request. Input tokens are counted from the request at routing
// time, so the same request always routes the same way but the winner is not
// predetermined by config alone. Candidates missing an eval score get 0 for
// that eval; candidates without a known price get a price score of 0 so
// unknown prices never look free.

// ~4 chars per token keeps the estimate deterministic without a tokenizer dependency.
const CHARS_PER_TOKEN = 4;
// Output token budget assumed when the request does not cap completion tokens.
const DEFAULT_OUTPUT_TOKEN_BUDGET = 1024;

export function selectModelHeuristic(args: {
  request: ChatCompletionRequest;
  candidateModels: string[];
  evals: RouterEval[];
  config: HeuristicRouterConfig;
  modelPrices: Record<string, RouterModelPrice>;
}): RoutingDecision {
  const [performanceWeight, priceWeight] = normalizedPair(args.config.performance_weight, args.config.price_weight);
  const inputTokens = estimateInputTokens(args.request);
  const performanceScores = performanceScoresByModel(args.candidateModels, args.evals, args.config.eval_weights ?? {});
  const priceScores = priceScoresByModel(args.candidateModels, args.modelPrices, inputTokens, outputTokenBudget(args.request));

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
      score += (weight / totalWeight) * normalizedEvalScore(card, model);
    }
    scores.set(model, score);
  }
  return scores;
}

function normalizedEvalScore(card: RouterEval, model: string): number {
  const row = card.scores.find((score) => score.model_id === model);
  if (!row || typeof row.score !== "number" || !Number.isFinite(row.score)) return 0;
  const normalized = (row.score - card.min_score) / (card.max_score - card.min_score);
  return Math.min(1, Math.max(0, normalized));
}

function priceScoresByModel(
  candidateModels: string[],
  modelPrices: Record<string, RouterModelPrice>,
  inputTokens: number,
  outputTokens: number,
): Map<string, number> {
  const estimatedCosts = new Map<string, number>();
  for (const model of candidateModels) {
    const price = modelPrices[model];
    if (!price || !isUsablePrice(price.input) || !isUsablePrice(price.output)) continue;
    estimatedCosts.set(model, inputTokens * price.input + outputTokens * price.output);
  }

  const scores = new Map<string, number>();
  const known = [...estimatedCosts.values()];
  if (known.length === 0) {
    for (const model of candidateModels) scores.set(model, 0);
    return scores;
  }
  const cheapest = Math.min(...known);
  const priciest = Math.max(...known);
  for (const model of candidateModels) {
    const cost = estimatedCosts.get(model);
    if (cost === undefined) {
      scores.set(model, 0);
      continue;
    }
    scores.set(model, priciest === cheapest ? 1 : (priciest - cost) / (priciest - cheapest));
  }
  return scores;
}

function isUsablePrice(value: unknown): boolean {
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

import { HttpError } from "../http/errors";
import {
  resolveCustomRuleCandidates,
  type CustomRuleCandidates,
} from "./custom_rules";
import { selectModelHeuristic } from "./heuristic";
import { selectModel, type SelectorRun } from "./routing";
import type {
  CandidateCostEstimate,
  ChatCompletionRequest,
  PreviousDecision,
  ResolvedRouter,
  RoutingCandidate,
  RoutingDecision,
  RoutingStrategy,
} from "../types";

export type RoutedDecision = {
  decision: RoutingDecision;
  run?: SelectorRun;
  details?: Record<string, unknown>;
};

export function isSelectorStrategy(
  strategy: RoutingStrategy,
): strategy is "slm" | "custom" {
  return strategy === "slm" || strategy === "custom";
}

type RouteDecisionArgs = {
  strategy: RoutingStrategy;
  payload: ChatCompletionRequest;
  candidates: RoutingCandidate[];
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  costEstimates: CandidateCostEstimate[];
  conversationId: string;
};

type StrategyCandidateArgs = Pick<
  RouteDecisionArgs,
  "strategy" | "candidates" | "credentials" | "previousDecision" | "costEstimates"
>;

export function candidatesForSpeculation(
  args: StrategyCandidateArgs,
): RoutingCandidate[] {
  if (args.strategy === "slm") return args.candidates;
  if (args.strategy !== "custom") return [];
  return resolveCustomCandidates(args)?.candidates ?? [];
}

export async function routeDecision(
  args: RouteDecisionArgs,
): Promise<RoutedDecision> {
  if (args.strategy === "heuristic") return routeHeuristic(args);
  if (args.strategy === "custom") return await routeCustom(args);
  return await routeSlm(args);
}

function routeHeuristic(args: RouteDecisionArgs): RoutedDecision {
  if (!args.credentials.heuristic_config) {
    throw new HttpError(
      502,
      "Router heuristic configuration is missing.",
      "heuristic_config_missing",
    );
  }
  return {
    decision: selectModelHeuristic({
      request: args.payload,
      candidates: args.candidates,
      evals: args.credentials.evals ?? [],
      config: args.credentials.heuristic_config,
      modelPrices: args.credentials.model_prices ?? {},
      costEstimates: args.costEstimates,
    }),
  };
}

async function routeCustom(args: RouteDecisionArgs): Promise<RoutedDecision> {
  const resolved = resolveCustomCandidates(args);
  if (!resolved) {
    throw new HttpError(
      502,
      "Router custom rule configuration is missing.",
      "custom_config_missing",
    );
  }
  if (resolved.candidates.length === 0) {
    const error = new HttpError(
      502,
      "No custom routing rule or default model/thinking-level pair is routable for this request.",
      "custom_no_routable_candidates",
    ) as HttpError & { decisionDetails?: Record<string, unknown> };
    error.decisionDetails = { custom_rules: resolved.audit };
    throw error;
  }
  const run = await selectModel({
    request: args.payload,
    candidates: resolved.candidates,
    evals: args.credentials.evals ?? [],
    previousDecision: args.previousDecision,
    costEstimates: resolved.costEstimates,
    customRules: resolved.rules,
    defaultTarget: resolved.defaultTarget,
    sessionId: args.conversationId,
  });
  return {
    decision: run.decision,
    run,
    details: { custom_rules: resolved.audit },
  };
}

function resolveCustomCandidates(
  args: StrategyCandidateArgs,
): CustomRuleCandidates | null {
  const config = args.credentials.custom_config;
  if (!config || !Array.isArray(config.rules) || config.rules.length === 0) {
    return null;
  }
  return resolveCustomRuleCandidates({
    config,
    candidates: args.candidates,
    costEstimates: args.costEstimates,
    previousDecision: args.previousDecision,
    modelPrices: args.credentials.model_prices ?? {},
  });
}

async function routeSlm(args: RouteDecisionArgs): Promise<RoutedDecision> {
  const run = await selectModel({
    request: args.payload,
    candidates: args.candidates,
    evals: args.credentials.evals ?? [],
    previousDecision: args.previousDecision,
    costEstimates: args.costEstimates,
    sessionId: args.conversationId,
  });
  return { decision: run.decision, run };
}

import type {
  ChatMessage,
  PreviousDecision,
  RoutingDecision,
  StrategyCandidateResolution,
} from "@dari/router-core";
import { publicCatalogSelectorEvals } from "../context/eval_catalog";
import { HttpError } from "../http/errors";
import { selectModel, type SelectorBackend, type SelectorRun } from "./routing";
import type { ResolvedRouter } from "../types";

export type RoutedDecision = {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
  run?: SelectorRun;
  details?: Record<string, unknown>;
};

type RouteDecisionArgs = {
  selectorMessages: ChatMessage[];
  resolution: StrategyCandidateResolution;
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  conversationId: string;
  selectorBackend: SelectorBackend;
};

export async function routeDecision(
  args: RouteDecisionArgs,
): Promise<RoutedDecision> {
  const { credentials, resolution } = args;
  const custom = resolution.strategy === "custom"
    ? resolution.custom
    : undefined;
  if (custom === null) {
    throw new HttpError(
      502,
      "Router custom rule configuration is missing.",
      "custom_config_missing",
    );
  }
  if (custom && resolution.candidates.length === 0) {
    const error = new HttpError(
      502,
      "No custom routing rule or default model/thinking-level pair is routable for this request.",
      "custom_no_routable_candidates",
    ) as HttpError & { decisionDetails?: Record<string, unknown> };
    error.decisionDetails = { custom_rules: custom.audit };
    throw error;
  }

  const run = await selectModel({
    request: {
      model: "dari/routing-selector",
      messages: args.selectorMessages,
    },
    candidates: resolution.candidates,
    evals: custom
      ? credentials.evals ?? []
      : [
          ...(credentials.evals ?? []),
          ...publicCatalogSelectorEvals(credentials.public_eval_catalog),
        ],
    previousDecision: args.previousDecision,
    costEstimates: resolution.costEstimates,
    sessionId: args.conversationId,
    ...(custom
      ? { customRules: custom.rules, defaultTarget: custom.defaultTarget }
      : {}),
    selectorBackend: args.selectorBackend,
    modelFallbackEnabled: credentials.model_fallback_enabled !== false,
    fallbackRequiresDifferentProvider:
      credentials.fallback_requires_different_provider !== false,
    imputeEvalScores: credentials.eval_score_imputation === true,
  });
  return {
    decision: run.decision,
    fallbackDecision: run.fallbackDecision,
    run,
    ...(custom ? { details: { custom_rules: custom.audit } } : {}),
  };
}

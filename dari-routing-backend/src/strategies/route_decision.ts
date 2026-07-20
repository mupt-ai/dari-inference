import { HttpError } from "../http/errors";
import { selectModel, type SelectorAdapter, type SelectorRun } from "./routing";
import type { StrategyCandidateResolution } from "./candidate_resolution";
import type {
  ChatCompletionRequest,
  PreviousDecision,
  ResolvedRouter,
  RoutingDecision,
} from "../types";

export type RoutedDecision = {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
  run?: SelectorRun;
  details?: Record<string, unknown>;
};

type RouteDecisionArgs = {
  payload: ChatCompletionRequest;
  resolution: StrategyCandidateResolution;
  credentials: ResolvedRouter;
  previousDecision?: PreviousDecision;
  conversationId: string;
  selectorAdapter?: SelectorAdapter;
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
    request: args.payload,
    candidates: resolution.candidates,
    evals: credentials.evals ?? [],
    previousDecision: args.previousDecision,
    costEstimates: resolution.costEstimates,
    sessionId: args.conversationId,
    ...(custom
      ? { customRules: custom.rules, defaultTarget: custom.defaultTarget }
      : {}),
    ...(args.selectorAdapter ? { selectorAdapter: args.selectorAdapter } : {}),
    modelFallbackEnabled: credentials.model_fallback_enabled !== false,
    fallbackRequiresDifferentProvider:
      credentials.fallback_requires_different_provider !== false,
  });
  return {
    decision: run.decision,
    fallbackDecision: run.fallbackDecision,
    run,
    ...(custom ? { details: { custom_rules: custom.audit } } : {}),
  };
}

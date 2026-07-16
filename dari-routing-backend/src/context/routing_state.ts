import { internalChatCompletionsToInteraction } from "../interaction/chat_completions";
import { resolveRouter } from "../strategies/routing";
import {
  buildSelectorInput,
  SELECTOR_SYSTEM_PROMPT,
  selectorSafeMessages,
  type SelectorInput,
} from "../strategies/selector_prompt";
import type {
  CandidateCostEstimate,
  ChatCompletionRequest,
  PreviousDecision,
  PublicEvalCatalogCard,
  ResolvedRouter,
  ResolvedRouterPrefixHit,
  RouterEval,
  RoutingCandidate,
} from "../types";
import { buildRoutingContext, type RoutingContext } from "./routing_context";
import type { CandidatePruningAudit } from "../pruning/candidate_pruning";

export type RoutingStateIdentity =
  | { apiKey: string; organizationId?: never }
  | { organizationId: string; apiKey?: never };

export type SerializableRoutingContext = {
  blockDepth: number;
  candidates: RoutingCandidate[];
  conversationId: string;
  costEstimates: CandidateCostEstimate[];
  previousDecision: PreviousDecision | null;
  pruning: CandidatePruningAudit | null;
  reportingCostEstimates: CandidateCostEstimate[];
  strategy: "slm";
  zdr: boolean;
};

export type ProductionRoutingState = {
  routing: SerializableRoutingContext;
  selectorInput: SelectorInput;
  selectorSystemPrompt: string;
};

export type ProductionRoutingExperiment = {
  publicEvalCatalog: PublicEvalCatalogCard[];
  sourceRoutingStrategy: ResolvedRouter["routing_strategy"];
  buildRoutingState: (args: {
    request: ChatCompletionRequest;
    evals: RouterEval[];
    candidates?: RoutingCandidate[];
    prefixHits?: ResolvedRouterPrefixHit[];
    previousDecision?: PreviousDecision;
  }) => Promise<ProductionRoutingState>;
};

export async function loadProductionRoutingExperiment(
  args: { routerId: string } & RoutingStateIdentity,
): Promise<ProductionRoutingExperiment> {
  const identity = "organizationId" in args
    ? { organizationId: args.organizationId }
    : { apiKey: args.apiKey };
  const credentials = await resolveRouter({
    routerId: args.routerId,
    ...identity,
    includePublicEvalCatalog: true,
  });
  const publicEvalCatalog = credentials.public_eval_catalog;
  if (publicEvalCatalog === undefined || publicEvalCatalog === null) {
    throw new Error("Router resolution did not return the public eval catalog");
  }
  // Experiments train the selector policy even when the source production
  // router currently serves custom or heuristic rules. Preserve every
  // production-owned candidate, credential, price, and eval field while
  // switching only the in-process strategy used to construct selector state.
  const experimentCredentials: ResolvedRouter = {
    ...credentials,
    routing_strategy: "slm",
    heuristic_config: null,
    custom_config: null,
  };
  return {
    publicEvalCatalog,
    sourceRoutingStrategy: credentials.routing_strategy,
    buildRoutingState: async (stateArgs) =>
      await buildProductionRoutingState({
        routerId: args.routerId,
        request: stateArgs.request,
        credentials: {
          ...credentialsForCandidateSubset(experimentCredentials, stateArgs.candidates),
          evals: stateArgs.evals,
          prefix_hits: stateArgs.prefixHits ?? [],
          public_eval_catalog: undefined,
        },
        previousDecision: stateArgs.previousDecision,
      }),
  };
}

export async function buildProductionRoutingState(args: {
  routerId: string;
  request: ChatCompletionRequest;
  credentials: ResolvedRouter;
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
}): Promise<ProductionRoutingState> {
  const interaction = internalChatCompletionsToInteraction(args.request);
  const context = await buildRoutingContext({
    routerId: args.routerId,
    interaction,
    payload: args.request,
    credentials: args.credentials,
    previousDecision: args.previousDecision,
  });
  if (context.strategy !== "slm") {
    throw new Error(
      `GRPO production routing state requires the slm strategy, got ${context.strategy}`,
    );
  }
  return {
    routing: serializableRoutingContext(context),
    selectorInput: buildSelectorInput({
      candidates: context.candidates,
      evals: args.evals ?? args.credentials.evals ?? [],
      previousDecision: context.previousDecision ?? null,
      costEstimates: context.costEstimates,
      messages: selectorSafeMessages(args.request.messages ?? []),
    }),
    selectorSystemPrompt: SELECTOR_SYSTEM_PROMPT,
  };
}

function serializableRoutingContext(
  context: RoutingContext,
): SerializableRoutingContext {
  return {
    blockDepth: context.blockDepth,
    candidates: context.candidates,
    conversationId: context.conversationId,
    costEstimates: context.costEstimates,
    previousDecision: context.previousDecision ?? null,
    pruning: context.pruning,
    reportingCostEstimates: context.reportingCostEstimates,
    strategy: "slm",
    zdr: context.zdr,
  };
}

function credentialsForCandidateSubset(
  credentials: ResolvedRouter,
  candidates: RoutingCandidate[] | undefined,
): ResolvedRouter {
  if (candidates === undefined) return credentials;

  const enabledModels = new Set(credentials.enabled_models);
  const levelsByModel = new Map<string, Set<RoutingCandidate["reasoningEffort"]>>();
  for (const candidate of candidates) {
    if (!enabledModels.has(candidate.model)) {
      throw new Error(`Candidate model ${candidate.model} is not enabled on the router`);
    }
    const enabledLevels = credentials.model_thinking_levels?.[candidate.model];
    if (enabledLevels && !enabledLevels.includes(candidate.reasoningEffort)) {
      throw new Error(
        `Candidate ${candidate.model}/${candidate.reasoningEffort} is not enabled on the router`,
      );
    }
    const levels = levelsByModel.get(candidate.model) ?? new Set();
    levels.add(candidate.reasoningEffort);
    levelsByModel.set(candidate.model, levels);
  }

  return {
    ...credentials,
    enabled_models: [...levelsByModel.keys()],
    model_thinking_levels: Object.fromEntries(
      [...levelsByModel].map(([model, levels]) => [model, [...levels]]),
    ),
  };
}

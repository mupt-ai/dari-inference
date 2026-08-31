import {
  SELECTOR_SYSTEM_PROMPT,
  buildSelectorInput,
  selectorSafeMessages,
  type CandidateCostEstimate,
  type CandidatePruningAudit,
  type PreviousDecision,
  type RouterEval,
  type RouterPrefixHit,
  type RoutingCandidate,
  type SelectorInput,
} from "@mupt-ai/dari-router/policy-engine";
import type { InteractionRequest } from "../interaction/types";
import { resolveRouter } from "../strategies/routing";
import type { PublicEvalCatalogCard, ResolvedRouter } from "../types";
import { publicCatalogSelectorEvals } from "./eval_catalog";
import { buildRoutingContext } from "./routing_context";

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
    interaction: InteractionRequest;
    evals: RouterEval[];
    candidates?: RoutingCandidate[];
    prefixHits?: RouterPrefixHit[];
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
  // router currently serves custom rules. Preserve every production-owned
  // candidate, credential, price, and eval field while switching only the
  // in-process strategy used to construct selector state.
  const experimentCredentials: ResolvedRouter = {
    ...credentials,
    routing_strategy: "slm",
    custom_config: null,
  };
  return {
    publicEvalCatalog,
    sourceRoutingStrategy: credentials.routing_strategy,
    buildRoutingState: async (stateArgs) =>
      await buildProductionRoutingState({
        routerId: args.routerId,
        interaction: stateArgs.interaction,
        credentials: {
          ...credentialsForCandidateSubset(experimentCredentials, stateArgs.candidates),
          evals: stateArgs.evals,
          prefix_hits: stateArgs.prefixHits ?? [],
        },
        previousDecision: stateArgs.previousDecision,
      }),
  };
}

export async function buildProductionRoutingState(args: {
  routerId: string;
  interaction: InteractionRequest;
  credentials: ResolvedRouter;
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
}): Promise<ProductionRoutingState> {
  const context = await buildRoutingContext({
    routerId: args.routerId,
    interaction: args.interaction,
    credentials: args.credentials,
    previousDecision: args.previousDecision,
  });
  const resolution = context.candidateResolution;
  if (resolution.strategy !== "slm") {
    throw new Error(
      `GRPO production routing state requires the slm strategy, got ${resolution.strategy}`,
    );
  }
  const safeSelectorMessages = selectorSafeMessages(context.selectorMessages);
  // Absent means ON so training-side frozen resolves, which predate the key,
  // keep lease-context behavior. Disabled routers must produce selector
  // inputs without the task and lease_history keys at all.
  const leaseContextEnabled = args.credentials.lease_context_enabled !== false;
  return {
    routing: {
      // Preserve the experiment-state wire field while production runtime
      // names the value for its only remaining purpose.
      blockDepth: context.leaseDepth,
      candidates: resolution.candidates,
      conversationId: context.conversationId,
      costEstimates: resolution.costEstimates,
      previousDecision: context.previousDecision ?? null,
      pruning: resolution.pruning,
      reportingCostEstimates: context.reportingCostEstimates,
      strategy: "slm",
      zdr: context.zdr,
    },
    selectorInput: buildSelectorInput({
      candidates: resolution.candidates,
      evals: args.evals ?? args.credentials.evals ?? [],
      previousDecision: context.previousDecision ?? null,
      costEstimates: resolution.costEstimates,
      messages: safeSelectorMessages,
      ...(leaseContextEnabled
        ? {
            task: safeSelectorMessages.find((message) => message.role === "user") ?? null,
            leaseHistory: context.leaseHistory ?? [],
          }
        : {}),
      imputeEvalScores: args.credentials.eval_score_imputation ?? false,
      imputationReferenceEvals: args.credentials.eval_score_imputation === true
        ? publicCatalogSelectorEvals(args.credentials.public_eval_catalog)
        : undefined,
    }),
    selectorSystemPrompt: SELECTOR_SYSTEM_PROMPT,
  };
}

export function credentialsForCandidateSubset(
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

// Production routing experiments for training: the gateway's routed runtime
// on the hosted platform, against a live or frozen router resolution.
import type {
  PreviousDecision,
  RouterEval,
  RouterPrefixHit,
  RoutingCandidate,
} from "@mupt-ai/dari-router/policy-engine";
import type { InteractionRequest } from "@mupt-ai/dari-gateway/interaction/types";
import { bindGatewayPlatform } from "@mupt-ai/dari-gateway/platform/platform";
import {
  createExperimentRoutedRuntimeReporter,
  runExplicitRoutedInteraction,
  type RoutedRuntimeResult,
  type SelectorBackend,
} from "@mupt-ai/dari-gateway/runtime/routed_runtime";
import type { ResolvedRouter } from "@mupt-ai/dari-gateway/types";
import {
  buildProductionRoutingState,
  credentialsForCandidateSubset,
  type ProductionRoutingExperiment,
} from "../context/routing_state";
import { hostedPlatform, resolveRouter } from "../platform/hosted_platform";

export * from "@mupt-ai/dari-gateway/runtime/routed_runtime";

export type ProductionRoutedRuntimeExperiment = ProductionRoutingExperiment & {
  runRoutedInteraction(args: {
    interaction: InteractionRequest;
    evals: RouterEval[];
    selectorBackend: SelectorBackend;
    candidates?: RoutingCandidate[];
    prefixHits?: RouterPrefixHit[];
    previousDecision?: PreviousDecision;
  }): Promise<RoutedRuntimeResult>;
};


export async function loadProductionRoutedRuntimeExperiment(
  args: {
    routerId: string;
    organizationId: string;
    apiKey?: string;
    // A router resolution captured earlier, so an experiment can run against a
    // fixed router without the control plane.
    frozenCredentials?: ResolvedRouter;
    // Whether missing eval scores are imputed for the experiment's own evals,
    // calibrated against the resolve's public eval catalog.
    evalScoreImputation: boolean;
  },
): Promise<ProductionRoutedRuntimeExperiment> {
  bindGatewayPlatform(hostedPlatform);
  const credentials =
    args.frozenCredentials ??
    (await resolveRouter({
      routerId: args.routerId,
      apiKey: requiredExperimentApiKey(args.apiKey),
      includePublicEvalCatalog: args.evalScoreImputation,
    }));
  if (args.evalScoreImputation && !credentials.public_eval_catalog?.length) {
    throw new Error(
      "Eval score imputation needs the router resolution's public eval catalog to calibrate against",
    );
  }
  // Every turn is served by exactly the model the policy chose: a fallback or
  // speculative turn would credit the chosen action with another model's
  // work, so a failing model fails the turn instead.
  const experimentCredentials: ResolvedRouter = {
    ...credentials,
    routing_strategy: "dari",
    custom_config: null,
    eval_score_imputation: args.evalScoreImputation,
    model_fallback_enabled: false,
    speculative_routing: false,
  };
  const buildCredentials = (stateArgs: {
    evals: RouterEval[];
    candidates?: RoutingCandidate[];
    prefixHits?: RouterPrefixHit[];
  }): ResolvedRouter => ({
    ...credentialsForCandidateSubset(experimentCredentials, stateArgs.candidates),
    evals: stateArgs.evals,
    prefix_hits: stateArgs.prefixHits ?? [],
  });

  return {
    buildRoutingState: async (stateArgs) =>
      buildProductionRoutingState({
        routerId: args.routerId,
        interaction: stateArgs.interaction,
        credentials: buildCredentials({
          evals: stateArgs.evals,
          candidates: stateArgs.candidates,
          prefixHits: stateArgs.prefixHits,
        }),
        previousDecision: stateArgs.previousDecision,
      }),
    runRoutedInteraction: async (stateArgs) =>
      runExplicitRoutedInteraction({
        routerId: args.routerId,
        interaction: stateArgs.interaction,
        credentials: buildCredentials({
          evals: stateArgs.evals,
          candidates: stateArgs.candidates,
          prefixHits: stateArgs.prefixHits,
        }),
        selectorBackend: stateArgs.selectorBackend,
        previousDecision: stateArgs.previousDecision,
        billable: false,
        reporter: createExperimentRoutedRuntimeReporter(),
      }),
  };
}

function requiredExperimentApiKey(apiKey: string | undefined): string {
  const normalized = apiKey?.trim();
  if (!normalized) {
    throw new Error(
      "Live production routing experiments require a routing API key.",
    );
  }
  return normalized;
}


import { randomUUID } from "node:crypto";

import {
  FIXED_TURN_COST_COMPARISON_TURNS,
  isRecord,
  sameRoutingCandidate,
  type ChatCompletionRequest,
  type PreviousDecision,
  type RouterPrefixHit,
  type RouterEval,
  type RoutingCandidate,
  type RoutingDecision,
} from "@dari/router-core";

import { buildRoutingContext } from "../context/routing_context";
import {
  buildProductionRoutingState,
  credentialsForCandidateSubset,
  type ProductionRoutingExperiment,
} from "../context/routing_state";
import { internalChatCompletionsToInteraction } from "../protocol/input/chat_completions";
import { interactionToChatCompletions } from "../protocol/output/chat_completions_request";
import type { InteractionRequest } from "../interaction/types";
import {
  completeNonStreaming,
  executeNonStreaming,
  executeStreaming,
  prepareProviderExecution,
  prepareStreamingExecution,
  startProviderCompletion,
  startProviderStream,
  type CompletedNonStreamingExecution,
  type ProviderChoice,
  type ProviderExecution,
  type StartedCompletion,
  type StartedStream,
} from "../providers/execution";
import { deriveFallbackDecision } from "../strategies/fallback_decision";
import {
  resolveRouter,
  type SelectorBackend,
  type SelectorBackends,
} from "../strategies/routing";
import { routeDecision, type RoutedDecision } from "../strategies/route_decision";
import { buildCompletedPrefixHit, scrubSecrets } from "../telemetry/report";
import { conversationTitleForRequest } from "../telemetry/conversation_title";
import type { ResolvedRouter } from "../types";
import { isRetryableProviderFailure } from "./provider_stream_outcome";
import type { PreparedRoutedCompletion } from "./prepare_routed_completion";
import { leasedRoutingDecision } from "./routing_lease.js";
import type { RoutedProtocol } from "./routed_protocol";
import {
  createExperimentRoutedRuntimeReporter,
  type RoutedRuntimeReporter,
} from "./runtime_reporter";
import { HttpError } from "../http/errors";

type SpeculativeExecution = {
  decision: RoutingDecision;
  execution: ProviderExecution;
} & (
  | { transport: "completion"; started: StartedCompletion }
  | {
      transport: "stream";
      started?: StartedStream;
      initialError?: unknown;
    }
);

type RuntimeExecutionPlan = {
  primary: ProviderChoice;
  primaryRetries: number;
  resolveFallback: () => Promise<ProviderChoice | null>;
  reportBarrier?: Promise<RoutedDecision>;
  startedCompletion?: StartedCompletion;
  startedStream?: StartedStream;
  initialStreamError?: unknown;
};

export type RoutedRuntimeResult = {
  routing: RoutingDecision;
  output: CompletedNonStreamingExecution["output"];
  prefixHit?: RouterPrefixHit;
};

export class RoutedRuntimeProviderSettledError extends Error {
  readonly name = "RoutedRuntimeProviderSettledError";
  readonly runtimeResult: RoutedRuntimeResult;
  readonly cause: unknown;

  constructor(
    message: string,
    runtimeResult: RoutedRuntimeResult,
    cause: unknown,
  ) {
    super(message);
    this.runtimeResult = runtimeResult;
    this.cause = cause;
  }
}

export type ExplicitRoutedInteractionArgs = {
  routerId: string;
  interaction: InteractionRequest;
  credentials: ResolvedRouter;
  selectorBackend: SelectorBackend;
  previousDecision?: PreviousDecision;
  billable?: boolean;
  reporter?: RoutedRuntimeReporter;
};

export type ProductionRoutedRuntimeExperiment = ProductionRoutingExperiment & {
  speculativeRouting: boolean;
  runRoutedChatCompletion(args: {
    request: ChatCompletionRequest;
    evals: RouterEval[];
    selectorBackend: SelectorBackend;
    candidates?: RoutingCandidate[];
    prefixHits?: RouterPrefixHit[];
    previousDecision?: PreviousDecision;
  }): Promise<RoutedRuntimeResult>;
};

export type {
  SelectorAdapter,
  SelectorAdapterArgs,
  SelectorBackend,
  SelectorRun,
} from "../strategies/routing";
export type {
  ExperimentRoutedRuntimeReporter,
  RoutedRuntimeReporter,
} from "./runtime_reporter";
export { createExperimentRoutedRuntimeReporter } from "./runtime_reporter";

export async function runPreparedRoutedCompletion(args: {
  prepared: PreparedRoutedCompletion;
  selectorBackends: SelectorBackends;
}): Promise<Response> {
  const plan = await prepareRuntimeExecution({
    prepared: args.prepared,
    selectorBackend: selectorBackendForPrepared(args.prepared, args.selectorBackends),
  });
  const { prepared } = args;
  if (!prepared.interaction.stream) {
    return executeNonStreaming({
      requestId: prepared.requestId,
      interaction: prepared.interaction,
      primary: plan.primary,
      primaryRetries: plan.primaryRetries,
      resolveFallback: plan.resolveFallback,
      reporter: prepared.reporter,
      protocol: prepared.protocol,
      startedCompletion: plan.startedCompletion,
      reportBarrier: plan.reportBarrier,
    });
  }
  const streaming = await prepareStreamingExecution({
    interaction: prepared.interaction,
    primary: plan.primary,
    primaryRetries: plan.primaryRetries,
    resolveFallback: plan.resolveFallback,
    reporter: prepared.reporter,
    startedStream: plan.startedStream,
    initialError: plan.initialStreamError,
  });
  return executeStreaming({
    requestId: prepared.requestId,
    interaction: prepared.interaction,
    choice: streaming.choice,
    reporter: prepared.reporter,
    protocol: prepared.protocol,
    startedStream: streaming.started,
    attempt: streaming.attempt,
    failedSetupLatencyMs: streaming.failedSetupLatencyMs,
    reportBarrier: plan.reportBarrier,
  });
}

export async function runPreparedRoutedInteraction(args: {
  prepared: PreparedRoutedCompletion;
  selectorBackend: SelectorBackend;
}): Promise<RoutedRuntimeResult> {
  if (args.prepared.interaction.stream) {
    throw new HttpError(
      400,
      "In-process routed runtime results only support non-streaming interactions.",
      "streaming_not_supported",
    );
  }
  const plan = await prepareRuntimeExecution({
    ...args,
    requireSelectorDecision: true,
  });
  const result = await completeNonStreaming({
    requestId: args.prepared.requestId,
    interaction: args.prepared.interaction,
    primary: plan.primary,
    primaryRetries: plan.primaryRetries,
    resolveFallback: plan.resolveFallback,
    reporter: args.prepared.reporter,
    protocol: args.prepared.protocol,
    startedCompletion: plan.startedCompletion,
    reportBarrier: plan.reportBarrier,
  });
  const routedResult = runtimeResult(result, args.prepared);
  if (result.reportBarrierError !== undefined) {
    throw new RoutedRuntimeProviderSettledError(
      errorMessage(result.reportBarrierError),
      routedResult,
      result.reportBarrierError,
    );
  }
  return routedResult;
}

export async function runExplicitRoutedInteraction(
  args: ExplicitRoutedInteractionArgs,
): Promise<RoutedRuntimeResult> {
  const prepared = await prepareExplicitRoutedCompletion(args);
  return runPreparedRoutedInteraction({
    prepared,
    selectorBackend: args.selectorBackend,
  });
}

export async function loadProductionRoutedRuntimeExperiment(
  args: {
    routerId: string;
    organizationId: string;
    // A router resolution captured earlier, so an experiment can run against a
    // fixed router without the control plane. Must already carry
    // public_eval_catalog, which live resolution requests explicitly.
    frozenCredentials?: ResolvedRouter;
  },
): Promise<ProductionRoutedRuntimeExperiment> {
  const credentials =
    args.frozenCredentials ??
    (await resolveRouter({
      routerId: args.routerId,
      organizationId: args.organizationId,
      includePublicEvalCatalog: true,
    }));
  const publicEvalCatalog = credentials.public_eval_catalog;
  if (publicEvalCatalog === undefined || publicEvalCatalog === null) {
    throw new Error("Router resolution did not return the public eval catalog");
  }
  const experimentCredentials: ResolvedRouter = {
    ...credentials,
    routing_strategy: "slm",
    custom_config: null,
  };
  const buildCredentials = (stateArgs: {
    evals: RouterEval[];
    candidates?: RoutingCandidate[];
    prefixHits?: RouterPrefixHit[];
  }): ResolvedRouter => ({
    ...credentialsForCandidateSubset(experimentCredentials, stateArgs.candidates),
    evals: stateArgs.evals,
    prefix_hits: stateArgs.prefixHits ?? [],
    public_eval_catalog: undefined,
  });

  return {
    publicEvalCatalog,
    sourceRoutingStrategy: credentials.routing_strategy,
    speculativeRouting: credentials.speculative_routing === true,
    buildRoutingState: async (stateArgs) =>
      buildProductionRoutingState({
        routerId: args.routerId,
        request: stateArgs.request,
        credentials: buildCredentials({
          evals: stateArgs.evals,
          candidates: stateArgs.candidates,
          prefixHits: stateArgs.prefixHits,
        }),
        previousDecision: stateArgs.previousDecision,
      }),
    runRoutedChatCompletion: async (stateArgs) =>
      runExplicitRoutedInteraction({
        routerId: args.routerId,
        interaction: internalChatCompletionsToInteraction(stateArgs.request),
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

async function prepareExplicitRoutedCompletion(
  args: ExplicitRoutedInteractionArgs,
): Promise<PreparedRoutedCompletion> {
  const payload = interactionToChatCompletions(args.interaction);
  const routing = await buildRoutingContext({
    routerId: args.routerId,
    interaction: args.interaction,
    payload,
    credentials: args.credentials,
    previousDecision: args.previousDecision,
  });
  return {
    requestId: randomUUID(),
    routerId: args.routerId,
    interaction: args.interaction,
    payload,
    protocol: inProcessProtocol,
    credentials: args.credentials,
    billable: args.billable ?? false,
    routing,
    reporter: args.reporter ?? createExperimentRoutedRuntimeReporter(),
  };
}

async function prepareRuntimeExecution(args: {
  prepared: PreparedRoutedCompletion;
  selectorBackend: SelectorBackend;
  requireSelectorDecision?: boolean;
}): Promise<RuntimeExecutionPlan> {
  const { prepared } = args;

  // Explicit in-process runs are selector experiments. They must observe the
  // selector even when production traffic is inside a lease.
  const leased = args.requireSelectorDecision
    ? null
    : leasedDecision(prepared);
  const speculative = leased
    ? null
    : await startSpeculativeExecution(prepared);
  if (!speculative) {
    const selected = leased
      ?? await selectDecision(prepared, null, args.selectorBackend);
    return selectedExecutionPlan(prepared, selected);
  }

  prepared.reporter.attachDecision(speculative.decision);
  const primary: ProviderChoice = {
    decision: speculative.decision,
    execution: speculative.execution,
    role: "primary",
  };
  const selectionPromise = selectDecision(
    prepared,
    speculative.decision,
    args.selectorBackend,
    args.requireSelectorDecision === true,
  );
  let fallbackPromise: Promise<ProviderChoice | null> | null = null;
  const resolveFallback = (): Promise<ProviderChoice | null> => {
    fallbackPromise ??= selectionPromise.then((selected) => {
      const decision = fallbackForPrimary(prepared, primary.decision, selected);
      if (decision) prepared.reporter.attachFallbackDecision(decision);
      return decision ? providerChoice(prepared, decision, "fallback") : null;
    });
    return fallbackPromise;
  };
  return {
    primary,
    primaryRetries: configuredPrimaryRetries(
      prepared.credentials.primary_retries,
    ),
    resolveFallback,
    reportBarrier: selectionPromise,
    startedCompletion:
      speculative.transport === "completion" ? speculative.started : undefined,
    startedStream:
      speculative.transport === "stream" ? speculative.started : undefined,
    initialStreamError:
      speculative.transport === "stream"
        ? speculative.initialError
        : undefined,
  };
}

// The selector's ten-turn projection is only valid when its action owns ten
// turns. Deriving lease position from the request keeps production behavior
// stateless across Cloud Run instances and process restarts.
function leasedDecision(
  prepared: PreparedRoutedCompletion,
): RoutedDecision | null {
  const lease = leasedRoutingDecision({
    strategy: prepared.routing.candidateResolution.strategy,
    messages: prepared.payload.messages ?? [],
    previousDecision: prepared.routing.previousDecision,
  });
  if (!lease) return null;

  // Billable traffic must reselect when credits are exhausted so a managed
  // incumbent cannot hide an available user-owned key behind the lease.
  if (prepared.billable && prepared.credentials.credit_exhausted) return null;

  const fallbackDecision = deriveFallbackDecision({
    candidates: prepared.routing.candidateResolution.candidates,
    selected: {
      model: lease.decision.selectedModel,
      reasoningEffort: lease.decision.reasoningEffort,
    },
    enabled: prepared.credentials.model_fallback_enabled !== false,
    requiresDifferentProvider:
      prepared.credentials.fallback_requires_different_provider !== false,
  });
  // Use attachServingDecision rather than attachDecision so next_model
  // follows the model that actually serves.  When fallback handles a
  // primary failure, nextDecision would otherwise remain pinned to the
  // failed primary and cause subsequent leased turns to retry it.
  prepared.reporter.attachServingDecision(lease.decision);
  prepared.reporter.attachFallbackDecision(fallbackDecision);
  prepared.reporter.attachDecisionDetails({
    routing_lease: {
      lease_turns: FIXED_TURN_COST_COMPARISON_TURNS,
      completed_turns: lease.completedTurns,
      turn_in_lease: lease.turnInLease,
    },
  });
  return { decision: lease.decision, fallbackDecision };
}

function selectedExecutionPlan(
  prepared: PreparedRoutedCompletion,
  selected: RoutedDecision,
): RuntimeExecutionPlan {
  return {
    primary: providerChoice(prepared, selected.decision, "primary"),
    primaryRetries: configuredPrimaryRetries(
      prepared.credentials.primary_retries,
    ),
    resolveFallback: async () =>
      selected.fallbackDecision
        ? providerChoice(prepared, selected.fallbackDecision, "fallback")
        : null,
  };
}

function selectorBackendForPrepared(
  prepared: PreparedRoutedCompletion,
  backends: SelectorBackends,
): SelectorBackend {
  return prepared.routing.candidateResolution.strategy === "custom"
    ? backends.llm
    : backends.grpoPolicy;
}

async function startSpeculativeExecution(
  prepared: PreparedRoutedCompletion,
): Promise<SpeculativeExecution | null> {
  const { credentials, interaction, routing } = prepared;
  const resolution = routing.candidateResolution;
  if (
    credentials.speculative_routing !== true ||
    credentials.credit_exhausted ||
    (resolution.strategy === "custom" && !resolution.custom) ||
    !routing.previousDecision
  ) {
    return null;
  }
  const previous = {
    model: routing.previousDecision.model,
    reasoningEffort: routing.previousDecision.reasoningEffort,
  };
  if (!resolution.candidates.some((candidate) => sameRoutingCandidate(candidate, previous))) {
    return null;
  }

  const decision: RoutingDecision = {
    selectedModel: previous.model,
    reasoningEffort: previous.reasoningEffort,
    reason:
      routing.previousDecision.reason ||
      "Continuing the previous model while selecting the next route.",
  };
  try {
    const execution = providerExecution(prepared, decision);
    if (interaction.stream) {
      try {
        const started = await startProviderStream({ interaction, execution });
        return { transport: "stream", decision, execution, started };
      } catch (initialError) {
        if (!isRetryableProviderFailure(initialError)) return null;
        return { transport: "stream", decision, execution, initialError };
      }
    }
    const started = startProviderCompletion({ interaction, execution });
    return { transport: "completion", decision, execution, started };
  } catch (error) {
    console.error(
      "speculative provider setup failed",
      scrubSecrets(error instanceof Error ? error.message : String(error)),
    );
    return null;
  }
}

async function selectDecision(
  prepared: PreparedRoutedCompletion,
  servingDecision: RoutingDecision | null,
  selectorBackend: SelectorBackend,
  requireSelectorDecision = false,
): Promise<RoutedDecision> {
  const { credentials, payload, reporter, routing } = prepared;
  try {
    const routed = await routeDecision({
      payload,
      resolution: routing.candidateResolution,
      credentials,
      previousDecision: routing.previousDecision,
      conversationId: routing.conversationId,
      selectorBackend,
    });
    if (routed.details) reporter.attachDecisionDetails(routed.details);
    const conversationTitle = conversationTitleForRequest({
      interaction: prepared.interaction,
      isNewConversation: routing.isNewConversation,
      zdr: routing.zdr,
    });
    if (conversationTitle !== null) {
      reporter.attachConversationTitle(conversationTitle);
    }
    if (servingDecision) {
      if (!routed.run) {
        throw new Error("Speculative routing completed without a selector run.");
      }
      reporter.attachSpeculativeSelectorRun(routed.run, servingDecision);
      reporter.attachDecisionDetails({
        speculative_routing: {
          serving_model: servingDecision.selectedModel,
          serving_reasoning_effort: servingDecision.reasoningEffort,
          next_model: routed.decision.selectedModel,
          next_reasoning_effort: routed.decision.reasoningEffort,
        },
      });
    } else if (routed.run) {
      reporter.attachSelectorRun(routed.run);
    } else {
      reporter.attachDecision(routed.decision);
      reporter.attachFallbackDecision(routed.fallbackDecision);
    }
    return routed;
  } catch (error) {
    const details = isRecord(error) && isRecord(error.decisionDetails)
      ? error.decisionDetails
      : null;
    if (details) reporter.attachDecisionDetails(details);
    if (!servingDecision) {
      reporter.reportSelectorFailure(error);
      throw error;
    }
    if (requireSelectorDecision) {
      throw error;
    }

    const code = error instanceof HttpError ? error.code : "selector_execution_failed";
    console.error(
      "speculative routing selector failed",
      JSON.stringify({
        code,
        message: scrubSecrets(error instanceof Error ? error.message : String(error)),
      }),
    );
    reporter.attachDecision(servingDecision);
    reporter.attachDecisionDetails({
      speculative_routing: {
        serving_model: servingDecision.selectedModel,
        serving_reasoning_effort: servingDecision.reasoningEffort,
        next_model: servingDecision.selectedModel,
        next_reasoning_effort: servingDecision.reasoningEffort,
        selector_error_code: code,
      },
    });
    return { decision: servingDecision };
  }
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function configuredPrimaryRetries(value: number | undefined): number {
  const retries = value ?? 1;
  return Number.isInteger(retries) && retries >= 0 && retries <= 5 ? retries : 1;
}

function fallbackForPrimary(
  prepared: PreparedRoutedCompletion,
  primary: RoutingDecision,
  selected: RoutedDecision,
): RoutingDecision | undefined {
  if (prepared.credentials.model_fallback_enabled === false) return undefined;
  return [selected.fallbackDecision, selected.decision].find(
    (candidate): candidate is RoutingDecision =>
      candidate !== undefined &&
      candidate.selectedModel !== primary.selectedModel,
  );
}

function providerChoice(
  prepared: PreparedRoutedCompletion,
  decision: RoutingDecision,
  role: ProviderChoice["role"],
): ProviderChoice {
  return {
    decision,
    execution: providerExecution(prepared, decision),
    role,
  };
}

function providerExecution(
  prepared: PreparedRoutedCompletion,
  decision: RoutingDecision,
): ProviderExecution {
  return prepareProviderExecution({
    decision,
    credentials: prepared.credentials,
    billable: prepared.billable,
    routerId: prepared.routerId,
    pricing: prepared.routing.pricing,
    conversationId: prepared.routing.conversationId,
    promptCacheKey: prepared.interaction.promptCacheKey,
  });
}

function runtimeResult(
  result: CompletedNonStreamingExecution,
  prepared: PreparedRoutedCompletion,
): RoutedRuntimeResult {
  const decision = result.choice.decision;
  const chain = prepared.routing.prefix.chainByModel.get(decision.selectedModel);
  const target = prepared.routing.prefix.targetByModel.get(decision.selectedModel);
  const usage = isRecord(result.output.usage) ? result.output.usage : null;
  const completedPrefix = chain === undefined || target === undefined
    ? null
    : buildCompletedPrefixHit({
        request: prepared.interaction,
        output: result.output,
        model: decision.selectedModel,
        nextModel: decision.selectedModel,
        nextReasoningEffort: decision.reasoningEffort,
        reasoningBucket: decision.reasoningEffort,
        reason: decision.reason,
        chain,
        looseChain: prepared.routing.prefix.looseChain,
        target,
        conversationId: prepared.routing.conversationId,
        blockDepth: prepared.routing.blockDepth,
        fingerprints: prepared.routing.prefix.fingerprints,
        usage,
      });
  return {
    routing: decision,
    output: result.output,
    ...(completedPrefix === null
      ? {}
      : { prefixHit: { ...completedPrefix, updated_at: new Date().toISOString() } }),
  };
}

const inProcessProtocol: RoutedProtocol = {
  responseBody: (args) => ({
    id: args.id,
    model: args.model,
    output: args.output,
    usage: args.output.usage,
    dari_routing: {
      selected_model: args.routing.selectedModel,
      reasoning_effort: args.routing.reasoningEffort,
      reason: args.routing.reason,
      ...(args.conversationId ? { conversation_id: args.conversationId } : {}),
    },
  }),
  streamBody: () => {
    throw new HttpError(
      400,
      "In-process routed runtime results only support non-streaming interactions.",
      "streaming_not_supported",
    );
  },
};

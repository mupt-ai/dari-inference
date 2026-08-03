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
import { internalBackendFetch } from "../platform/internal_backend";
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
import { trackBackgroundTelemetry } from "../telemetry/background";
import { estimateBenchmarkReplay } from "../telemetry/benchmark_replay";
import { buildCompletedPrefixHit, reportPendingLease, scrubSecrets } from "../telemetry/report";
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
  const receivedAt = new Date();
  const routing = await buildRoutingContext({
    routerId: args.routerId,
    interaction: args.interaction,
    payload,
    credentials: args.credentials,
    previousDecision: args.previousDecision,
    receivedAt,
  });
  return {
    requestId: randomUUID(),
    routerId: args.routerId,
    receivedAt,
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

  // Generate a conversation title on every request path (including
  // lease-held and SLM turns) so the turn-10 rerun always fires.
  const conversationTitle = conversationTitleForRequest({
    interaction: prepared.interaction,
    isNewConversation: prepared.routing.isNewConversation,
    zdr: prepared.routing.zdr,
  });
  if (conversationTitle !== null) {
    prepared.reporter.attachConversationTitle(conversationTitle);
  }

  // Persisted policy leases (negotiated {action, turns}) take precedence.
  // Explicit in-process runs are selector experiments: they must observe the
  // selector and must not consume or prefetch live conversations' leases.
  const held = args.requireSelectorDecision ? null : leaseHoldDecision(prepared);
  if (held) {
    // Serving-only attach: nextDecision stays unset so if a fallback serves
    // this turn, execution's attachServingDecision moves both the prefix's
    // next_model and the countdown off the failed pair — fallback breaks the
    // lease by design.
    prepared.reporter.attachServingDecision(held);
    prepared.reporter.attachDecisionDetails({
      decision_source: "lease_hold",
      lease_hold: {
        model: held.selectedModel,
        reasoning_effort: held.reasoningEffort,
        turns_remaining_after: held.leaseTurnsRemaining ?? 0,
      },
    });
    // Prefetch fires on the turn that leaves lag turns of lease including
    // itself — training stashes at turnIndex === endTurn - lag, and this
    // turn's pre-decrement countdown equals the lag exactly then. Firing
    // unconditionally (rather than skipping when a pending lease exists)
    // means a stale pending from a failed consume is overwritten with a
    // fresh decision before the next expiry can re-adopt it.
    if (prepared.routing.activeLease?.turnsRemaining === LEASE_DECISION_TURN_LAG) {
      trackBackgroundTelemetry(prefetchNextLease(prepared, args.selectorBackend));
    }
    return selectedExecutionPlan(prepared, committedLeaseDecision(prepared, held));
  }
  const adopted = args.requireSelectorDecision ? null : pendingLeaseDecision(prepared);
  if (adopted) {
    prepared.reporter.attachServingDecision(adopted);
    prepared.reporter.attachDecisionDetails({
      decision_source: "prefetched_lease",
      lease_prefetch_adopted: {
        model: adopted.selectedModel,
        reasoning_effort: adopted.reasoningEffort,
        turns_remaining_after: adopted.leaseTurnsRemaining ?? 0,
      },
    });
    prepared.reporter.attachAdoptedSelectorOutput({
      outputText: prepared.routing.pendingLease?.outputText ?? null,
      reason: adopted.reason,
      candidates: prepared.routing.candidateResolution.candidates,
    });
    // Consume the prefetched decision so a later expiry cannot re-adopt it.
    // Awaited with a cap: the clear is one small internal write, and losing
    // it silently would leave the stale lease adoptable. Even if the capped
    // wait elapses, the next lease's own prefetch overwrites the stale rows
    // before its expiry (the menu's shortest lease exceeds the lag).
    await withTimeout(
      reportPendingLease({
        routerId: prepared.routerId,
        conversationId: prepared.routing.conversationId,
        decidedAtDepth: prepared.routing.blockDepth,
        lease: null,
      }),
      PENDING_LEASE_CLEAR_WAIT_MS,
    );
    return selectedExecutionPlan(prepared, committedLeaseDecision(prepared, adopted));
  }

  // The stateless ten-turn hold covers per-turn policies. A lease-negotiating
  // backend must reach the selector at expiry — the modulo hold would mask it
  // — so the negotiated protocol bypasses it entirely.
  const leased = args.requireSelectorDecision || (await selectorNegotiatesLeases(args.selectorBackend))
    ? null
    : leasedDecision(prepared);
  const speculative = leased
    ? null
    : await startSpeculativeExecution(prepared);
  if (!speculative) {
    const selected = leased
      ?? await selectDecision(prepared, null, args.selectorBackend);
    if (!leased) {
      prepared.reporter.attachDecisionDetails({ decision_source: "selector" });
    }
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
    decision_source: "lease_hold",
    routing_lease: {
      lease_turns: FIXED_TURN_COST_COMPARISON_TURNS,
      completed_turns: lease.completedTurns,
      turn_in_lease: lease.turnInLease,
    },
  });
  return { decision: lease.decision, fallbackDecision };
}

// Wraps a lease-held (or adopted) decision with a runtime-derived fallback so
// a mid-lease provider failure degrades like any other turn instead of
// erroring the request. The fallback serving is what breaks the lease: the
// completed prefix then follows the served pair without a countdown.
function committedLeaseDecision(
  prepared: PreparedRoutedCompletion,
  decision: RoutingDecision,
): RoutedDecision {
  const fallbackDecision = deriveFallbackDecision({
    candidates: prepared.routing.candidateResolution.candidates,
    selected: {
      model: decision.selectedModel,
      reasoningEffort: decision.reasoningEffort,
    },
    enabled: prepared.credentials.model_fallback_enabled !== false,
    requiresDifferentProvider:
      prepared.credentials.fallback_requires_different_provider !== false,
  });
  if (fallbackDecision) prepared.reporter.attachFallbackDecision(fallbackDecision);
  return fallbackDecision ? { decision, fallbackDecision } : { decision };
}

async function selectorNegotiatesLeases(backend: SelectorBackend): Promise<boolean> {
  if (backend.negotiatedLeaseTurns === undefined) return false;
  return (await backend.negotiatedLeaseTurns()).length > 0;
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

// How many turns before lease expiry the next decision is prefetched.
// Matches the training runs' --decision-turn-lag so the policy's information
// set at decision time is the same one it trained on.
const LEASE_DECISION_TURN_LAG = 2;

// Upper bound on how long the adoption turn waits for its consume-clear.
const PENDING_LEASE_CLEAR_WAIT_MS = 1500;

function withTimeout(task: Promise<void>, capMs: number): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, capMs);
    void task.finally(() => {
      clearTimeout(timer);
      resolve();
    });
  });
}

// Runs the routing decision for the next lease against this turn's state and
// stamps the result onto the conversation's prefix rows. Failures only cost
// the prefetch: expiry falls back to a synchronous decision.
async function prefetchNextLease(
  prepared: PreparedRoutedCompletion,
  selectorBackend: SelectorBackend,
): Promise<void> {
  try {
    const routed = await routeDecision({
      payload: prepared.payload,
      resolution: prepared.routing.candidateResolution,
      credentials: prepared.credentials,
      previousDecision: prepared.routing.previousDecision,
      conversationId: prepared.routing.conversationId,
      selectorBackend,
    });
    const remaining = routed.decision.leaseTurnsRemaining;
    if (remaining === undefined) {
      console.error("lease prefetch returned a per-turn decision; skipping");
      return;
    }
    await reportPendingLease({
      routerId: prepared.routerId,
      conversationId: prepared.routing.conversationId,
      decidedAtDepth: prepared.routing.blockDepth,
      lease: {
        model: routed.decision.selectedModel,
        reasoningEffort: routed.decision.reasoningEffort,
        // The strategy assumes its granting turn serves the pair; a
        // prefetched grant starts serving at adoption, so the full grant is
        // stored and adoption stamps remaining = turns - 1.
        turns: remaining + 1,
        reason: routed.decision.reason,
        outputText: routed.run?.outputText ?? null,
      },
    });
  } catch (error) {
    console.error(
      "lease prefetch failed",
      scrubSecrets(error instanceof Error ? error.message : String(error)),
    );
  }
}

// Adopts the lease prefetched before the previous one expired. The pair was
// re-validated against this request's candidates during preparation.
function pendingLeaseDecision(
  prepared: PreparedRoutedCompletion,
): RoutingDecision | null {
  const pending = prepared.routing.pendingLease;
  if (pending === undefined) return null;
  if (prepared.routing.candidateResolution.strategy === "custom") return null;
  if (prepared.billable && prepared.credentials.credit_exhausted) return null;
  const stillCandidate = prepared.routing.candidateResolution.candidates.some(
    (candidate) =>
      candidate.model === pending.model &&
      candidate.reasoningEffort === pending.reasoningEffort,
  );
  if (!stillCandidate) return null;
  return {
    selectedModel: pending.model,
    reasoningEffort: pending.reasoningEffort,
    // Distinguishable from a synchronous grant in activity and responses:
    // this decision was made turns ago and adopted here without a policy call.
    reason: pending.reason === null
      ? `Prefetched: policy leased ${pending.model}/${pending.reasoningEffort} ` +
        `for ${pending.turns} turns.`
      : `Prefetched: ${pending.reason}`,
    leaseTurnsRemaining: pending.turns - 1,
  };
}

// A leased conversation serves its committed pair without consulting the
// selector: the policy already paid the decision cost when it granted the
// lease, and holding is what keeps the provider cache warm. The lease
// dissolves when its target stops being a candidate (core drops it during
// preparation) or when the countdown reaches zero.
function leaseHoldDecision(
  prepared: PreparedRoutedCompletion,
): RoutingDecision | null {
  const lease = prepared.routing.activeLease;
  if (lease === undefined) return null;
  if (prepared.routing.candidateResolution.strategy === "custom") return null;
  // Billable traffic must reselect when credits are exhausted so a managed
  // incumbent cannot hide an available user-owned key behind the lease.
  if (prepared.billable && prepared.credentials.credit_exhausted) return null;
  const stillCandidate = prepared.routing.candidateResolution.candidates.some(
    (candidate) =>
      candidate.model === lease.model &&
      candidate.reasoningEffort === lease.reasoningEffort,
  );
  if (!stillCandidate) return null;
  return {
    selectedModel: lease.model,
    reasoningEffort: lease.reasoningEffort,
    reason: `Lease hold: ${lease.turnsRemaining} committed turns remaining.`,
    leaseTurnsRemaining: lease.turnsRemaining - 1,
  };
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
    // Title generation moved to prepareRuntimeExecution so it fires on
    // lease-held and SLM paths as well as the direct-selector path.
    if (servingDecision) {
      if (!routed.run) {
        throw new Error("Speculative routing completed without a selector run.");
      }
      reporter.attachSpeculativeSelectorRun(routed.run, servingDecision);
      reporter.attachDecisionDetails({
        decision_source: "speculative_selector",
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
      decision_source: "speculative_selector",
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

function tokenCount(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value)
    ? Math.max(0, Math.trunc(value))
    : 0;
}

function runtimeResult(
  result: CompletedNonStreamingExecution,
  prepared: PreparedRoutedCompletion,
): RoutedRuntimeResult {
  const decision = result.choice.decision;
  const chain = prepared.routing.prefix.chainByModel.get(decision.selectedModel);
  const target = prepared.routing.prefix.targetByModel.get(decision.selectedModel);
  const usage = isRecord(result.output.usage) ? result.output.usage : null;
  const inputTokens = tokenCount(usage?.input);
  const cacheReadTokens = tokenCount(usage?.cacheRead);
  const cacheWriteTokens = tokenCount(usage?.cacheWrite);
  const outputTokens = tokenCount(usage?.output);
  const benchmarkReplay = estimateBenchmarkReplay({
    enabledModels: prepared.credentials.enabled_models,
    modelPrices: prepared.credentials.model_prices ?? {},
    priorHit: prepared.routing.identityHit,
    receivedAtMs: prepared.receivedAt.getTime(),
    promptTokens: inputTokens + cacheReadTokens + cacheWriteTokens,
    outputTokens,
  });
  const completedPrefix = chain === undefined || target === undefined
    ? null
    : buildCompletedPrefixHit({
        request: prepared.interaction,
        output: result.output,
        model: decision.selectedModel,
        nextModel: decision.selectedModel,
        nextReasoningEffort: decision.reasoningEffort,
        reasoningBucket: decision.reasoningEffort,
        leaseTurnsRemaining: decision.leaseTurnsRemaining ?? null,
        reason: decision.reason,
        chain,
        looseChain: prepared.routing.prefix.looseChain,
        target,
        conversationId: prepared.routing.conversationId,
        blockDepth: prepared.routing.blockDepth,
        fingerprints: prepared.routing.prefix.fingerprints,
        usage,
        benchmarkReplayDepth: benchmarkReplay.depth,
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

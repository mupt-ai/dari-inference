import { errorResponse, HttpError } from "../http/errors";
import type { InteractionRequest } from "../interaction/types";
import { isRetryableProviderFailure } from "./provider_stream_outcome";
import {
  executeNonStreaming,
  executeStreaming,
  prepareStreamingExecution,
  prepareProviderExecution,
  startProviderCompletion,
  startProviderStream,
  type ProviderChoice,
  type ProviderExecution,
  type StartedCompletion,
  type StartedStream,
} from "../providers/execution";
import {
  routeDecision,
  type RoutedDecision,
} from "../strategies/route_decision";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import { assertCreditAvailableBeforeRouting } from "../telemetry/usage";
import {
  isRecord,
  sameRoutingCandidate,
  type RoutingDecision,
} from "../types";
import { prepareRoutedCompletion, type PreparedRoutedCompletion } from "./prepare_routed_completion";
import type { RoutedProtocol } from "./routed_protocol";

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

export async function handleRoutedCompletion(args: {
  request: Request;
  routerId: string;
  apiKey: string;
  payload: InteractionRequest;
  responseBody: RoutedProtocol["responseBody"];
  streamBody: RoutedProtocol["streamBody"];
}): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const prepared = await prepareRoutedCompletion({
      request: args.request,
      routerId: args.routerId,
      apiKey: args.apiKey,
      interaction: args.payload,
      protocol: { responseBody: args.responseBody, streamBody: args.streamBody },
      receivedAt,
      startedMs,
    });
    reporter = prepared.reporter;
    assertCreditAvailableBeforeRouting(prepared.billable, prepared.credentials);

    const speculative = await startSpeculativeExecution(prepared);
    let primary: ProviderChoice;
    let selectionPromise: Promise<RoutedDecision>;
    let reportBarrier: Promise<RoutedDecision> | undefined;
    if (speculative) {
      reporter.attachDecision(speculative.decision);
      primary = {
        decision: speculative.decision,
        execution: speculative.execution,
        role: "primary",
      };
      selectionPromise = selectDecision(prepared, speculative.decision);
      reportBarrier = selectionPromise;
    } else {
      const selected = await selectDecision(prepared, null);
      selectionPromise = Promise.resolve(selected);
      primary = providerChoice(prepared, selected.decision, "primary");
    }
    let fallbackPromise: Promise<ProviderChoice | null> | null = null;
    const resolveFallback = (): Promise<ProviderChoice | null> => {
      fallbackPromise ??= selectionPromise.then((selected) => {
        const decision = fallbackForPrimary(prepared, primary.decision, selected);
        if (decision) prepared.reporter.attachFallbackDecision(decision);
        return decision ? providerChoice(prepared, decision, "fallback") : null;
      });
      return fallbackPromise;
    };
    const primaryRetries = configuredPrimaryRetries(prepared.credentials.primary_retries);
    const common = {
      requestId: prepared.requestId,
      interaction: prepared.interaction,
      primary,
      primaryRetries,
      resolveFallback,
      reporter,
      protocol: prepared.protocol,
      reportBarrier,
    };

    if (!prepared.interaction.stream) {
      return await executeNonStreaming({
        ...common,
        startedCompletion:
          speculative?.transport === "completion" ? speculative.started : undefined,
      });
    }
    const streaming = await prepareStreamingExecution({
      interaction: prepared.interaction,
      primary,
      primaryRetries,
      resolveFallback,
      reporter,
      startedStream:
        speculative?.transport === "stream" ? speculative.started : undefined,
      initialError:
        speculative?.transport === "stream"
          ? speculative.initialError
          : undefined,
    });
    return await executeStreaming({
      requestId: prepared.requestId,
      interaction: prepared.interaction,
      choice: streaming.choice,
      reporter,
      protocol: prepared.protocol,
      startedStream: streaming.started,
      attempt: streaming.attempt,
      failedSetupLatencyMs: streaming.failedSetupLatencyMs,
      reportBarrier,
    });
  } catch (error) {
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}

async function startSpeculativeExecution(
  prepared: PreparedRoutedCompletion,
): Promise<SpeculativeExecution | null> {
  const { credentials, interaction, routing } = prepared;
  const resolution = routing.candidateResolution;
  if (
    credentials.speculative_routing !== true ||
    credentials.credit_exhausted ||
    resolution.strategy === "heuristic" ||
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
): Promise<RoutedDecision> {
  const { credentials, payload, reporter, routing } = prepared;
  try {
    const routed = await routeDecision({
      payload,
      resolution: routing.candidateResolution,
      credentials,
      previousDecision: routing.previousDecision,
      conversationId: routing.conversationId,
    });
    if (routed.details) reporter.attachDecisionDetails(routed.details);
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

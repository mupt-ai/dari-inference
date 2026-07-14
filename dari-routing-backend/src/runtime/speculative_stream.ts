import {
  prepareProviderExecution,
  reportStreamOutcome,
  streamHeaders,
  type ProviderExecution,
} from "../providers/execution";
import { streamInteractionModel } from "../providers/pi";
import { speculativeRoutingCandidate } from "../providers/speculative_completion";
import {
  candidatesForSpeculation,
  isSelectorStrategy,
  routeDecision,
  type RoutedDecision,
} from "../strategies/route_decision";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import type { ProviderStreamOutcome } from "./provider_stream_outcome";
import type { PreparedRoutedCompletion } from "./prepare_routed_completion";
import { HttpError } from "../http/errors";
import type { RoutingDecision } from "../types";

export async function tryExecuteSpeculativeStreaming(
  prepared: PreparedRoutedCompletion,
): Promise<Response | null> {
  const { credentials, interaction, reporter, routing } = prepared;
  if (!interaction.stream) return null;
  const candidates = candidatesForSpeculation({
    strategy: routing.strategy,
    candidates: routing.candidates,
    credentials,
    previousDecision: routing.previousDecision,
    costEstimates: routing.costEstimates,
  });
  const servingCandidate = speculativeRoutingCandidate({
    enabled:
      credentials.speculative_routing === true &&
      isSelectorStrategy(routing.strategy),
    previousDecision: routing.previousDecision,
    candidates,
    credentials,
  });
  if (!servingCandidate) return null;

  const servingDecision: RoutingDecision = {
    selectedModel: servingCandidate.model,
    reasoningEffort: servingCandidate.reasoningEffort,
    reason:
      routing.previousDecision?.reason ||
      "Continuing the previous model for this speculative stream.",
  };
  try {
    const execution = prepareProviderExecution({
      decision: servingDecision,
      credentials,
      billable: prepared.billable,
      routerId: prepared.routerId,
      pricing: routing.pricing,
      conversationId: routing.conversationId,
      promptCacheKey: interaction.promptCacheKey,
    });
    return await executeSpeculativeStreaming({
      prepared,
      servingDecision,
      execution,
      reporter,
      selectNext: () =>
        routeDecision({
          strategy: routing.strategy,
          payload: prepared.payload,
          candidates: routing.candidates,
          credentials,
          previousDecision: routing.previousDecision,
          costEstimates: routing.costEstimates,
          conversationId: routing.conversationId,
        }),
    });
  } catch (error) {
    // No response bytes have been returned when setup throws, so the normal
    // selector-first stream path remains a safe fallback.
    console.error(
      "speculative stream setup failed",
      scrubSecrets(error instanceof Error ? error.message : String(error)),
    );
    return null;
  }
}

async function executeSpeculativeStreaming(args: {
  prepared: PreparedRoutedCompletion;
  servingDecision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  selectNext: () => Promise<RoutedDecision>;
}): Promise<Response> {
  const { execution, prepared, reporter } = args;
  const providerStartedMs = Date.now();
  // The incumbent starts before the selector. It owns this stream; selection
  // chooses only the model recorded for the next request.
  const providerStream = await streamInteractionModel({
    model: execution.model,
    request: prepared.interaction,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.sessionId,
    selectedReasoningEffort: execution.reasoningEffort,
  });
  reporter.attachDecision(args.servingDecision);
  const nextDecision = args.selectNext()
    .then((routed) => {
      if (!routed.run) {
        throw new Error("Speculative stream completed without a selector run.");
      }
      reporter.attachSpeculativeStreamSelectorRun(routed.run, args.servingDecision);
      if (routed.details) reporter.attachDecisionDetails(routed.details);
      reporter.attachDecisionDetails({
        speculative_stream: {
          serving_model: execution.model,
          serving_reasoning_effort: execution.reasoningEffort,
          next_model: routed.decision.selectedModel,
          next_reasoning_effort: routed.decision.reasoningEffort,
        },
      });
      return routed.decision;
    })
    .catch((error) => {
      const code = error instanceof HttpError ? error.code : "selector_execution_failed";
      console.error(
        "speculative stream selector failed",
        JSON.stringify({
          code,
          message: scrubSecrets(error instanceof Error ? error.message : String(error)),
        }),
      );
      reporter.attachDecision(args.servingDecision);
      reporter.attachDecisionDetails({
        speculative_stream: {
          serving_model: execution.model,
          serving_reasoning_effort: execution.reasoningEffort,
          next_model: execution.model,
          next_reasoning_effort: execution.reasoningEffort,
          selector_error_code: code,
        },
      });
      return args.servingDecision;
    });

  let settled = false;
  const settle = async (outcome: ProviderStreamOutcome, waitForIngest: boolean): Promise<void> => {
    if (settled) return;
    settled = true;
    await nextDecision;
    reportStreamOutcome({
      outcome,
      requestId: prepared.requestId,
      interaction: prepared.interaction,
      decision: args.servingDecision,
      execution,
      reporter,
      protocol: prepared.protocol,
      providerLatencyMs: Date.now() - providerStartedMs,
    });
    if (waitForIngest) await reporter.waitForReport();
  };

  return new Response(
    prepared.protocol.streamBody({
      id: prepared.requestId,
      model: execution.model,
      routing: args.servingDecision,
      events: providerStream.events,
      source: providerStream.source,
      request: prepared.interaction,
      conversationId: execution.conversationId,
      // Deltas remain immediate. Only protocol completion waits until the
      // persisted prefix contains the selector's next_model.
      beforeClose: (outcome) => settle(outcome, true),
      // Cancellation cannot hold the disconnected response open, but still
      // settles selection and reporting in the background.
      onFinal: (outcome) => {
        void settle(outcome, false);
      },
    }),
    { headers: streamHeaders(execution) },
  );
}

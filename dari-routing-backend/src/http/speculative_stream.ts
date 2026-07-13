import {
  prepareProviderExecution,
  type ProviderExecution,
} from "../providers/execution";
import { sseStream } from "../providers/openai";
import { streamModel } from "../providers/pi";
import { speculativeRoutingModel } from "../providers/speculative_completion";
import {
  candidateModelsForSpeculation,
  isSelectorStrategy,
  routeDecision,
  type RoutedDecision,
} from "../strategies/route_decision";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import { reportRoutingUsage } from "../telemetry/usage";
import type { ChatCompletionRequest, RoutingDecision } from "../types";
import { HttpError } from "./errors";
import type { PreparedChatCompletion } from "./prepare_chat_completion";

export async function tryExecuteSpeculativeStreaming(
  prepared: PreparedChatCompletion,
): Promise<Response | null> {
  const { credentials, payload, reporter, routing } = prepared;
  if (payload.stream !== true) return null;
  const candidateModels = candidateModelsForSpeculation({
    strategy: routing.strategy,
    candidateModels: routing.candidateModels,
    credentials,
    previousDecision: routing.previousDecision,
    costEstimates: routing.costEstimates,
  });
  const speculativeModel = speculativeRoutingModel({
    enabled:
      credentials.speculative_routing === true &&
      isSelectorStrategy(routing.strategy),
    previousDecision: routing.previousDecision,
    candidateModels,
    credentials,
  });
  if (!speculativeModel) return null;

  const servingDecision: RoutingDecision = {
    selectedModel: speculativeModel,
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
      defaultReasoningEffort: credentials.default_reasoning_effort,
    });
    return await executeSpeculativeStreaming({
      requestId: prepared.requestId,
      payload,
      servingDecision,
      execution,
      reporter,
      selectNext: () =>
        routeDecision({
          strategy: routing.strategy,
          payload,
          candidateModels: routing.candidateModels,
          credentials,
          previousDecision: routing.previousDecision,
          costEstimates: routing.costEstimates,
          conversationId: routing.conversationId,
          reasoningEffortByModel: routing.reasoningEffortByModel,
        }),
    });
  } catch (error) {
    // No bytes have been returned if stream setup throws here, so fall
    // back to the normal selector-first stream path.
    console.error(
      "speculative stream setup failed",
      scrubSecrets(error instanceof Error ? error.message : String(error)),
    );
    return null;
  }
}

export async function executeSpeculativeStreaming(args: {
  requestId: string;
  payload: ChatCompletionRequest;
  servingDecision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  selectNext: () => Promise<RoutedDecision>;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  // Start the incumbent provider before the selector. Once this stream is
  // returned it owns the current turn; selection only chooses the next turn.
  const events = await streamModel({
    model: execution.model,
    request: args.payload,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.conversationId,
    defaultReasoningEffort: execution.defaultReasoningEffort,
  });
  reporter.attachDecision(args.servingDecision);
  const nextDecision = args
    .selectNext()
    .then((routed) => {
      if (!routed.run) {
        throw new Error("Speculative stream completed without a selector run.");
      }
      reporter.attachSpeculativeStreamSelectorRun(routed.run, args.servingDecision);
      if (routed.details) reporter.attachDecisionDetails(routed.details);
      reporter.attachDecisionDetails({
        speculative_stream: {
          serving_model: execution.model,
          next_model: routed.decision.selectedModel,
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
          next_model: execution.model,
          selector_error_code: code,
        },
      });
      return args.servingDecision;
    });

  let settled = false;
  const settle = async (
    finalMessage: Record<string, unknown> | null,
    errored: boolean,
    waitForIngest: boolean,
  ): Promise<void> => {
    if (settled) return;
    settled = true;
    const providerLatencyMs = Date.now() - providerStartedMs;
    if (
      execution.usageContext &&
      finalMessage &&
      !errored &&
      finalMessage.stopReason !== "error" &&
      finalMessage.stopReason !== "aborted"
    ) {
      void reportRoutingUsage(execution.usageContext, finalMessage);
    }
    await nextDecision;
    reporter.reportProviderOutcome({
      message: finalMessage,
      errored,
      providerLatencyMs,
    });
    if (waitForIngest) await reporter.waitForReport();
  };

  return new Response(
    sseStream({
      id: args.requestId,
      model: execution.model,
      routing: args.servingDecision,
      events,
      conversationId: execution.conversationId,
      // Tokens stream as soon as the incumbent produces them. Only terminal
      // completion waits, ensuring an immediate follow-up sees next_model.
      beforeClose: (finalMessage, errored) => settle(finalMessage, errored, true),
      // Client cancellation cannot wait for a response barrier; still settle
      // reporting asynchronously so provider outcomes are not lost.
      onFinal: (finalMessage, errored) => {
        void settle(finalMessage, errored, false);
      },
    }),
    {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        ...execution.headers,
      },
    },
  );
}

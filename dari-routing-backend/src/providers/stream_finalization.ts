import type { RoutingDecision } from "@mupt-ai/dari-router/policy-engine";

import type { InteractionRequest } from "../interaction/types";
import { captureOperationalError } from "../observability/sentry";
import type { ProviderStreamOutcome } from "../runtime/provider_stream_outcome";
import type { ReportBarrier } from "../runtime/report_barrier";
import type { RoutedProtocol } from "../runtime/routed_protocol";
import type { RoutedRuntimeReporter } from "../runtime/runtime_reporter";
import {
  reportRoutingUsage,
  type RoutingUsageContext,
} from "../telemetry/usage";

type StreamExecutionFacts = {
  model: string;
  conversationId: string;
  usageContext: RoutingUsageContext | undefined;
};

type CreateStreamFinalizerArgs = {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: StreamExecutionFacts;
  reporter: RoutedRuntimeReporter;
  protocol: RoutedProtocol;
  providerLatencyMs: () => number;
  role: "primary" | "fallback";
  attempt: number;
  reportBarrier?: ReportBarrier;
};

export type StreamFinalizer = (
  outcome: ProviderStreamOutcome,
  holdClose: boolean,
) => Promise<void>;

export function createStreamFinalizer(
  args: CreateStreamFinalizerArgs,
): StreamFinalizer {
  let finalization: Promise<void> | undefined;

  return async (outcome, holdClose) => {
    finalization ??= finalizeOnce(args, outcome);
    await finalization;
    // The response terminator waits for the fast prefix-state write. A client
    // cancellation has nothing left to hold, so its onFinal path skips this.
    if (holdClose) await args.reporter.waitForPrefixEntryWrite();
  };
}

async function finalizeOnce(
  args: CreateStreamFinalizerArgs,
  outcome: ProviderStreamOutcome,
): Promise<void> {
  if (args.reportBarrier) {
    const result = await args.reportBarrier;
    if (!result.ok) {
      captureOperationalError(result.error, {
        code: "routing_report_barrier_failed",
        requestId: args.requestId,
        routerId: args.execution.usageContext?.routerId,
      });
    }
  }

  try {
    await reportStreamOutcome(args, outcome);
  } catch (error) {
    captureOperationalError(error, {
      code: "stream_report_finalization_failed",
      requestId: args.requestId,
      routerId: args.execution.usageContext?.routerId,
    });
  }
}

async function reportStreamOutcome(
  args: CreateStreamFinalizerArgs,
  outcome: ProviderStreamOutcome,
): Promise<void> {
  if (outcome.status === "completed") {
    args.reporter.recordProviderAttempt({
      model: args.decision.selectedModel,
      reasoning_effort: args.decision.reasoningEffort,
      role: args.role,
      attempt: args.attempt,
      outcome: "completed",
    });
    const responseBody = args.protocol.responseBody({
      id: args.requestId,
      model: args.execution.model,
      output: outcome.output,
      request: args.interaction,
      routing: args.decision,
      conversationId: args.execution.conversationId,
    });
    args.reporter.reportProviderOutcome({
      status: "completed",
      output: outcome.output,
      responseBody,
      providerLatencyMs: args.providerLatencyMs(),
    });
    if (args.execution.usageContext) {
      await reportRoutingUsage(args.execution.usageContext, outcome.message);
    }
    return;
  }

  if (outcome.status === "provider_error") {
    args.reporter.recordProviderAttempt({
      model: args.decision.selectedModel,
      reasoning_effort: args.decision.reasoningEffort,
      role: args.role,
      attempt: args.attempt,
      outcome: "terminal_error",
    });
    args.reporter.reportProviderOutcome({
      status: "provider_error",
      message: outcome.message,
      providerLatencyMs: args.providerLatencyMs(),
    });
    return;
  }

  args.reporter.reportProviderOutcome({
    status: "aborted",
    providerLatencyMs: args.providerLatencyMs(),
  });
}

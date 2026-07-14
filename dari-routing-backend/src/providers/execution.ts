import type { ModelPricing, PricingLookup } from "../context/cost";
import { HttpError } from "../http/errors";
import { piMessageToInteractionOutput } from "../interaction/pi_output";
import type { InteractionRequest, ProviderIdentity } from "../interaction/types";
import { providerForModel } from "../models/ids";
import type { ProviderStreamOutcome } from "../runtime/provider_stream_outcome";
import type { RoutedProtocol } from "../runtime/routed_protocol";
import { providerKeyForSelectedModel } from "../strategies/routing";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import {
  reportRoutingUsage,
  usageContextFor,
  type RoutingUsageContext,
} from "../telemetry/usage";
import type {
  ReasoningEffort,
  ResolvedRouter,
  ResolvedRouterModelConfig,
  RoutingDecision,
} from "../types";
import {
  completeInteractionModel,
  streamInteractionModel,
  type ProviderEventStream,
} from "./pi";

type ProviderCallConfig = {
  model: string;
  apiKey: string;
  pricing: ModelPricing | null;
  config: ResolvedRouterModelConfig | undefined;
  conversationId: string;
  sessionId: string;
  reasoningEffort: ReasoningEffort;
};

export type ProviderExecution = ProviderCallConfig & {
  usageContext: RoutingUsageContext | undefined;
  headers: Record<string, string>;
};

type CompletedProviderCall = {
  message: Record<string, unknown>;
  source: ProviderIdentity;
  providerLatencyMs: number;
  providerStartedAt: Date;
};

export type StartedCompletion = {
  promise: Promise<CompletedProviderCall>;
};

export type StartedStream = {
  providerStream: ProviderEventStream;
  providerStartedMs: number;
};

export function prepareProviderExecution(args: {
  decision: RoutingDecision;
  credentials: ResolvedRouter;
  billable: boolean;
  routerId: string;
  pricing: PricingLookup;
  conversationId: string;
  promptCacheKey?: string;
}): ProviderExecution {
  const model = args.decision.selectedModel;
  // A missing key-source declaration is treated as a user-owned key, so an
  // unknown control-plane value can never trigger managed-key billing.
  const keySource = args.credentials.provider_key_sources?.[providerForModel(model)] ?? "user";
  return {
    model,
    apiKey: providerKeyForSelectedModel({ selectedModel: model, credentials: args.credentials }),
    pricing: args.pricing(model),
    config: args.credentials.model_configs?.[model],
    conversationId: args.conversationId,
    sessionId: args.promptCacheKey?.trim() ? args.promptCacheKey : args.conversationId,
    reasoningEffort: args.decision.reasoningEffort,
    usageContext: usageContextFor({
      billable: args.billable,
      credentials: args.credentials,
      routerId: args.routerId,
      selectedModel: model,
      keySource,
    }),
    headers: {
      "X-Dari-Selected-Model": model,
      "X-Dari-Thinking-Level": args.decision.reasoningEffort,
      "X-Dari-Provider-Key-Source": keySource,
      "X-Dari-Conversation-Id": args.conversationId,
    },
  };
}

async function completeProvider(args: {
  interaction: InteractionRequest;
  execution: ProviderCallConfig;
}): Promise<CompletedProviderCall> {
  const providerStartedAt = new Date();
  const completion = await completeInteractionModel({
    model: args.execution.model,
    request: args.interaction,
    apiKey: args.execution.apiKey,
    pricing: args.execution.pricing,
    config: args.execution.config,
    sessionId: args.execution.sessionId,
    selectedReasoningEffort: args.execution.reasoningEffort,
  });
  return {
    ...completion,
    providerLatencyMs: Date.now() - providerStartedAt.getTime(),
    providerStartedAt,
  };
}

export function startProviderCompletion(args: {
  interaction: InteractionRequest;
  execution: ProviderExecution;
}): StartedCompletion {
  const promise = completeProvider(args);
  promise.catch(() => undefined);
  return { promise };
}

export async function startProviderStream(args: {
  interaction: InteractionRequest;
  execution: ProviderExecution;
}): Promise<StartedStream> {
  const providerStartedMs = Date.now();
  const providerStream = await streamInteractionModel({
    model: args.execution.model,
    request: args.interaction,
    apiKey: args.execution.apiKey,
    pricing: args.execution.pricing,
    config: args.execution.config,
    sessionId: args.execution.sessionId,
    selectedReasoningEffort: args.execution.reasoningEffort,
  });
  return { providerStream, providerStartedMs };
}

export async function executeNonStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  protocol: RoutedProtocol;
  startedCompletion?: StartedCompletion;
  reportBarrier?: Promise<unknown>;
}): Promise<Response> {
  const { execution, reporter } = args;
  let completion: CompletedProviderCall;
  if (args.startedCompletion) {
    try {
      completion = await args.startedCompletion.promise;
      if (providerFailed(completion.message)) {
        completion = await completeProvider({ interaction: args.interaction, execution });
      }
    } catch {
      completion = await completeProvider({ interaction: args.interaction, execution });
    }
  } else {
    completion = await completeProvider({ interaction: args.interaction, execution });
  }
  if (args.reportBarrier) await args.reportBarrier;

  if (providerFailed(completion.message)) {
    reporter.reportProviderOutcome({
      status: "provider_error",
      message: completion.message,
      providerLatencyMs: completion.providerLatencyMs,
    });
    throw new HttpError(502, providerErrorMessage(completion.message), "provider_execution_failed");
  }

  const output = piMessageToInteractionOutput(
    completion.message,
    completion.source,
    args.interaction,
  );
  const responseBody = args.protocol.responseBody({
    id: args.requestId,
    model: execution.model,
    output,
    request: args.interaction,
    routing: args.decision,
    conversationId: execution.conversationId,
  });
  reporter.reportProviderOutcome({
    status: "completed",
    message: completion.message,
    output,
    responseBody,
    providerLatencyMs: completion.providerLatencyMs,
  });
  if (execution.usageContext) {
    await reportRoutingUsage(
      { ...execution.usageContext, startedAt: completion.providerStartedAt },
      completion.message,
    );
  }
  if (args.reportBarrier) await reporter.waitForReport();
  return Response.json(responseBody, { headers: execution.headers });
}

export async function executeStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  protocol: RoutedProtocol;
  startedStream?: StartedStream;
  reportBarrier?: Promise<unknown>;
}): Promise<Response> {
  const { execution, reporter } = args;
  const started = args.startedStream ?? await startProviderStream(args);
  let settled = false;
  const finalize = async (
    outcome: ProviderStreamOutcome,
    waitForIngest: boolean,
  ): Promise<void> => {
    if (settled) return;
    settled = true;
    if (args.reportBarrier) await args.reportBarrier;
    reportStreamOutcome({
      outcome,
      requestId: args.requestId,
      interaction: args.interaction,
      decision: args.decision,
      execution,
      reporter,
      protocol: args.protocol,
      providerLatencyMs: Date.now() - started.providerStartedMs,
    });
    if (waitForIngest) await reporter.waitForReport();
  };
  return new Response(
    args.protocol.streamBody({
      id: args.requestId,
      model: execution.model,
      routing: args.decision,
      events: started.providerStream.events,
      source: started.providerStream.source,
      request: args.interaction,
      conversationId: execution.conversationId,
      beforeClose: args.reportBarrier ? (outcome) => finalize(outcome, true) : undefined,
      onFinal: (outcome) => {
        void finalize(outcome, false);
      },
    }),
    { headers: streamHeaders(execution) },
  );
}

function reportStreamOutcome(args: {
  outcome: ProviderStreamOutcome;
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  protocol: RoutedProtocol;
  providerLatencyMs: number;
}): void {
  if (args.outcome.status === "completed") {
    const responseBody = args.protocol.responseBody({
      id: args.requestId,
      model: args.execution.model,
      output: args.outcome.output,
      request: args.interaction,
      routing: args.decision,
      conversationId: args.execution.conversationId,
    });
    args.reporter.reportProviderOutcome({
      ...args.outcome,
      responseBody,
      providerLatencyMs: args.providerLatencyMs,
    });
    if (args.execution.usageContext) {
      void reportRoutingUsage(args.execution.usageContext, args.outcome.message);
    }
    return;
  }
  args.reporter.reportProviderOutcome({
    ...args.outcome,
    providerLatencyMs: args.providerLatencyMs,
  });
}

function streamHeaders(execution: ProviderExecution): Record<string, string> {
  return {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    ...execution.headers,
  };
}

function providerFailed(message: Record<string, unknown>): boolean {
  return message.stopReason === "error" || message.stopReason === "aborted";
}

function providerErrorMessage(message: Record<string, unknown>): string {
  return typeof message.errorMessage === "string" && message.errorMessage.trim()
    ? scrubSecrets(message.errorMessage)
    : "Provider request failed.";
}

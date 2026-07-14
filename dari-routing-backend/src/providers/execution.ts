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
import { completeInteractionModel, streamInteractionModel } from "./pi";

export type ProviderCallConfig = {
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

export type SpeculativeProvider = {
  model: string;
  reasoningEffort: ReasoningEffort;
  promise: Promise<CompletedProviderCall>;
};

export function providerCallConfigForModel(args: {
  model: string;
  credentials: ResolvedRouter;
  pricing: PricingLookup;
  conversationId: string;
  promptCacheKey?: string;
  reasoningEffort: ReasoningEffort;
}): ProviderCallConfig {
  return {
    model: args.model,
    apiKey: providerKeyForSelectedModel({
      selectedModel: args.model,
      credentials: args.credentials,
    }),
    pricing: args.pricing(args.model),
    config: args.credentials.model_configs?.[args.model],
    conversationId: args.conversationId,
    sessionId: args.promptCacheKey?.trim() ? args.promptCacheKey : args.conversationId,
    reasoningEffort: args.reasoningEffort,
  };
}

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
  const call = providerCallConfigForModel({
    model,
    credentials: args.credentials,
    pricing: args.pricing,
    conversationId: args.conversationId,
    promptCacheKey: args.promptCacheKey,
    reasoningEffort: args.decision.reasoningEffort,
  });
  // A missing key-source declaration is treated as a user-owned key, so an
  // unknown control-plane value can never trigger managed-key billing.
  const keySource = args.credentials.provider_key_sources?.[providerForModel(model)] ?? "user";
  return {
    ...call,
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

export async function completeProvider(args: {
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

export async function executeNonStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  protocol: RoutedProtocol;
  speculativeProvider: SpeculativeProvider | null;
}): Promise<Response> {
  const { execution, reporter } = args;
  let completion: CompletedProviderCall;
  if (
    args.speculativeProvider?.model === execution.model &&
    args.speculativeProvider.reasoningEffort === execution.reasoningEffort
  ) {
    try {
      completion = await args.speculativeProvider.promise;
      if (providerFailed(completion.message)) {
        completion = await completeProvider({ interaction: args.interaction, execution });
      }
    } catch {
      completion = await completeProvider({ interaction: args.interaction, execution });
    }
  } else {
    completion = await completeProvider({ interaction: args.interaction, execution });
  }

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
  return Response.json(responseBody, { headers: execution.headers });
}

export async function executeStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  protocol: RoutedProtocol;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  const providerStream = await streamInteractionModel({
    model: execution.model,
    request: args.interaction,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.sessionId,
    selectedReasoningEffort: execution.reasoningEffort,
  });
  return new Response(
    args.protocol.streamBody({
      id: args.requestId,
      model: execution.model,
      routing: args.decision,
      events: providerStream.events,
      source: providerStream.source,
      request: args.interaction,
      conversationId: execution.conversationId,
      onFinal: (outcome) => {
        reportStreamOutcome({
          outcome,
          requestId: args.requestId,
          interaction: args.interaction,
          decision: args.decision,
          execution,
          reporter,
          protocol: args.protocol,
          providerLatencyMs: Date.now() - providerStartedMs,
        });
      },
    }),
    { headers: streamHeaders(execution) },
  );
}

export function reportStreamOutcome(args: {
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

export function streamHeaders(execution: ProviderExecution): Record<string, string> {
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

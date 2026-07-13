import type { ModelPricing, PricingLookup } from "../context/cost";
import { modelPricingForRouter } from "../context/pricing";
import { HttpError } from "../http/errors";
import { providerForModel } from "../models/ids";
import { providerKeyForSelectedModel } from "../strategies/routing";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import {
  reportRoutingUsage,
  usageContextFor,
  type RoutingUsageContext,
} from "../telemetry/usage";
import type {
  ChatCompletionRequest,
  ReasoningEffort,
  ResolvedRouter,
  ResolvedRouterModelConfig,
  RoutingDecision,
} from "../types";
import { chatCompletionResponse, sseStream } from "./openai";
import { completeModel, streamModel } from "./pi";

export type ProviderCallConfig = {
  model: string;
  apiKey: string;
  pricing: ModelPricing | null;
  config: ResolvedRouterModelConfig | undefined;
  conversationId: string;
  defaultReasoningEffort?: ReasoningEffort;
};

export type ProviderExecution = ProviderCallConfig & {
  usageContext: RoutingUsageContext | undefined;
  headers: Record<string, string>;
};

export type ProviderCompletion = {
  message: Record<string, unknown>;
  providerLatencyMs: number;
  providerStartedAt: Date;
};

export type SpeculativeProvider = {
  model: string;
  promise: Promise<ProviderCompletion>;
};

export function providerCallConfigForModel(args: {
  model: string;
  credentials: ResolvedRouter;
  pricing: PricingLookup | null;
  conversationId: string;
  defaultReasoningEffort?: ReasoningEffort;
}): ProviderCallConfig {
  return {
    model: args.model,
    apiKey: providerKeyForSelectedModel({
      selectedModel: args.model,
      credentials: args.credentials,
    }),
    pricing:
      args.pricing?.(args.model) ??
      modelPricingForRouter(args.credentials, args.model),
    config: args.credentials.model_configs?.[args.model],
    conversationId: args.conversationId,
    defaultReasoningEffort: args.defaultReasoningEffort,
  };
}

export function prepareProviderExecution(args: {
  decision: RoutingDecision;
  credentials: ResolvedRouter;
  billable: boolean;
  routerId: string;
  pricing: PricingLookup | null;
  conversationId: string;
  defaultReasoningEffort?: ReasoningEffort;
}): ProviderExecution {
  const model = args.decision.selectedModel;
  const call = providerCallConfigForModel({
    model,
    credentials: args.credentials,
    pricing: args.pricing,
    conversationId: args.conversationId,
    defaultReasoningEffort: args.defaultReasoningEffort,
  });
  // A provider missing from provider_key_sources counts as a user key:
  // never bill or gate a key source the control plane did not declare.
  const keySource = args.credentials.provider_key_sources?.[providerForModel(model)] ?? "user";
  const usageContext = usageContextFor({
    billable: args.billable,
    credentials: args.credentials,
    routerId: args.routerId,
    selectedModel: model,
    keySource,
  });
  return {
    ...call,
    usageContext,
    headers: {
      "X-Dari-Selected-Model": model,
      "X-Dari-Provider-Key-Source": keySource,
      "X-Dari-Conversation-Id": args.conversationId,
    },
  };
}

// Streams respond 200 immediately; the terminal outcome (report and billing)
// is classified in sseStream's onFinal hook once the provider finishes.
export async function executeStreaming(args: {
  requestId: string;
  payload: ChatCompletionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
}): Promise<Response> {
  const { execution, reporter } = args;
  const providerStartedMs = Date.now();
  const events = await streamModel({
    model: execution.model,
    request: args.payload,
    apiKey: execution.apiKey,
    pricing: execution.pricing,
    config: execution.config,
    sessionId: execution.conversationId,
    defaultReasoningEffort: execution.defaultReasoningEffort,
  });
  return new Response(
    sseStream({
      id: args.requestId,
      model: execution.model,
      routing: args.decision,
      events,
      conversationId: execution.conversationId,
      onFinal: (finalMessage, errored) => {
        reporter.reportProviderOutcome({
          message: finalMessage,
          errored,
          providerLatencyMs: Date.now() - providerStartedMs,
        });
        // Bill once when the provider finished the generation, including
        // when the client disconnected after the done event; errored,
        // aborted, and mid-generation-disconnect streams are not billed.
        if (
          execution.usageContext &&
          finalMessage &&
          !errored &&
          finalMessage.stopReason !== "error" &&
          finalMessage.stopReason !== "aborted"
        ) {
          void reportRoutingUsage(execution.usageContext, finalMessage);
        }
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

export async function completeProvider(args: {
  payload: ChatCompletionRequest;
  execution: ProviderCallConfig;
}): Promise<ProviderCompletion> {
  const providerStartedAt = new Date();
  const message = await completeModel({
    model: args.execution.model,
    request: args.payload,
    apiKey: args.execution.apiKey,
    pricing: args.execution.pricing,
    config: args.execution.config,
    sessionId: args.execution.conversationId,
    defaultReasoningEffort: args.execution.defaultReasoningEffort,
  });
  return {
    message,
    providerLatencyMs: Date.now() - providerStartedAt.getTime(),
    providerStartedAt,
  };
}

export async function executeNonStreaming(args: {
  requestId: string;
  payload: ChatCompletionRequest;
  decision: RoutingDecision;
  execution: ProviderExecution;
  reporter: RequestReporter;
  speculativeProvider: SpeculativeProvider | null;
}): Promise<Response> {
  const { execution, reporter } = args;
  let providerCompletion: ProviderCompletion;
  if (args.speculativeProvider?.model === execution.model) {
    try {
      providerCompletion = await args.speculativeProvider.promise;
      if (providerFailed(providerCompletion.message)) {
        providerCompletion = await completeProvider({ payload: args.payload, execution });
      }
    } catch {
      providerCompletion = await completeProvider({ payload: args.payload, execution });
    }
  } else {
    providerCompletion = await completeProvider({ payload: args.payload, execution });
  }
  const { message, providerLatencyMs, providerStartedAt } = providerCompletion;
  if (providerFailed(message)) {
    reporter.reportProviderOutcome({ message, providerLatencyMs });
    throw new HttpError(
      502,
      providerErrorMessage(message),
      "provider_execution_failed",
    );
  }
  const responseBody = chatCompletionResponse({
    id: args.requestId,
    model: execution.model,
    message,
    routing: args.decision,
    conversationId: execution.conversationId,
  });
  reporter.reportProviderOutcome({ message, responseBody, providerLatencyMs });
  if (execution.usageContext) {
    await reportRoutingUsage(
      { ...execution.usageContext, startedAt: providerStartedAt },
      message,
    );
  }
  return Response.json(responseBody, { headers: execution.headers });
}

function providerFailed(message: Record<string, unknown>): boolean {
  return message.stopReason === "error" || message.stopReason === "aborted";
}

function providerErrorMessage(message: Record<string, unknown>): string {
  return typeof message.errorMessage === "string" && message.errorMessage.trim()
    ? scrubSecrets(message.errorMessage)
    : "Provider request failed.";
}

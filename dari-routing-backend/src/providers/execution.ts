import {
  isRecord,
  type ModelPricing,
  type PricingLookup,
  type ReasoningEffort,
  type RoutingDecision,
} from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "../http/errors";
import { executionProviderForModel } from "../models/execution_provider";
import { piMessageToInteractionOutput } from "./pi_output";
import type { InteractionRequest, ProviderIdentity } from "../interaction/types";
import {
  isProviderFailureMessage,
  providerFailureFromCaught,
  providerFailureFromEvent,
  type ProviderStreamOutcome,
} from "../runtime/provider_stream_outcome";
import type { RoutedRuntimeReporter } from "../runtime/runtime_reporter";
import type { RoutedProtocol } from "../runtime/routed_protocol";
import { providerAuthForSelectedModel } from "../strategies/routing";
import { scrubSecrets, scrubSecretValues } from "../telemetry/scrub";
import {
  reportRoutingUsage,
  usageContextFor,
  type RoutingUsageContext,
} from "../telemetry/usage";
import type {
  ProviderAuth,
  ResolvedRouter,
  ResolvedRouterModelConfig,
} from "../types";
import {
  completeInteractionModel,
  streamInteractionModel,
  type ProviderEventStream,
} from "./pi";

type ProviderCallConfig = {
  model: string;
  apiKey: string;
  auth: ProviderAuth;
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

export type ProviderChoice = {
  decision: RoutingDecision;
  execution: ProviderExecution;
  role: "primary" | "fallback";
};

export type ResolveFallbackChoice = () => Promise<ProviderChoice | null>;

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

export type PreparedStreamExecution = {
  choice: ProviderChoice;
  started: StartedStream;
  attempt: number;
  failedSetupLatencyMs: number;
};

export type CompletedNonStreamingExecution = {
  choice: ProviderChoice;
  output: ReturnType<typeof piMessageToInteractionOutput>;
  responseBody: Record<string, unknown>;
  reportBarrierError?: unknown;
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
  const provider = executionProviderForModel(args.credentials, model);
  const keySource = args.credentials.provider_key_sources?.[provider] ?? "user";
  const auth = providerAuthForSelectedModel({
    selectedModel: model,
    credentials: args.credentials,
  });
  return {
    model,
    apiKey: auth.type === "bearer" ? auth.apiKey : "",
    auth,
    pricing: args.pricing(model),
    config: openRouterConfig(
      args.credentials.model_configs?.[model],
      args.credentials.zdr === true,
    ),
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

function openRouterConfig(
  config: ResolvedRouterModelConfig | undefined,
  zdr: boolean,
): ResolvedRouterModelConfig | undefined {
  if (!config || config.provider !== "openrouter" || !zdr) return config;
  return {
    ...config,
    openrouter_routing: { data_collection: "deny", zdr: true },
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
    auth: args.execution.auth,
    pricing: args.execution.pricing,
    config: args.execution.config,
    sessionId: args.execution.sessionId,
    selectedReasoningEffort: args.execution.reasoningEffort,
  });
  return {
    ...completion,
    message: scrubProviderMessage(completion.message, args.execution.auth),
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
    auth: args.execution.auth,
    pricing: args.execution.pricing,
    config: args.execution.config,
    sessionId: args.execution.sessionId,
    selectedReasoningEffort: args.execution.reasoningEffort,
  });
  return {
    providerStream: {
      ...providerStream,
      events: scrubProviderEvents(providerStream.events, args.execution.auth),
    },
    providerStartedMs,
  };
}

type PrimedStream =
  | { outcome: "continue"; events: AsyncIterable<Record<string, unknown>> }
  | { outcome: "error"; error: unknown };

async function primeProviderStream(
  events: AsyncIterable<Record<string, unknown>>,
): Promise<PrimedStream> {
  const iterator = events[Symbol.asyncIterator]();
  const prefix: Record<string, unknown>[] = [];
  try {
    let result = await iterator.next();
    while (!result.done) {
      const event = result.value;
      const failure = initialStreamFailure(event);
      if (failure) {
        await closeAsyncIterator(iterator);
        return { outcome: "error", error: new Error(providerErrorMessage(failure)) };
      }
      prefix.push(event);
      // Pi and the Responses API emit lifecycle metadata before the provider
      // accepts the prompt. Keep priming until actual model output so prompt
      // rejections and connection failures remain inside the fallback boundary.
      if (isMeaningfulStreamEvent(event)) {
        return continueWithPrefix(prefix, iterator);
      }
      result = await iterator.next();
    }
  } catch (error) {
    await closeAsyncIterator(iterator);
    throw error;
  }
  await closeAsyncIterator(iterator);
  return {
    outcome: "error",
    error: new Error("Provider stream ended without a terminal event."),
  };
}

function initialStreamFailure(
  event: Record<string, unknown>,
): Record<string, unknown> | null {
  if (event.type === "error") return providerFailureFromEvent(event);
  if (
    event.type === "done" &&
    isRecord(event.message) &&
    isProviderFailureMessage(event.message)
  ) {
    return event.message;
  }
  return null;
}

function isMeaningfulStreamEvent(event: Record<string, unknown>): boolean {
  if (event.type === "done") return true;
  if (event.type === "text_delta" || event.type === "thinking_delta") {
    return typeof event.delta === "string" && event.delta.length > 0;
  }
  if (
    event.type === "toolcall_start" ||
    event.type === "toolcall_delta" ||
    event.type === "toolcall_end" ||
    event.type === "server_tool_call_start" ||
    event.type === "server_tool_call_end" ||
    event.type === "tool_search_result_start" ||
    event.type === "tool_search_result_end"
  ) {
    return true;
  }
  if (event.type !== "provider_event" || !isRecord(event.event)) return false;
  const type = event.event.type;
  if (typeof type !== "string") return false;
  if (type.startsWith("response.web_search_call.")) return true;
  return type === "response.output_item.added" &&
    isRecord(event.event.item) && event.event.item.type === "web_search_call";
}

function continueWithPrefix(
  prefix: Record<string, unknown>[],
  iterator: AsyncIterator<Record<string, unknown>>,
): PrimedStream {
  return {
    outcome: "continue",
    events: {
      async *[Symbol.asyncIterator]() {
        let exhausted = false;
        try {
          yield* prefix;
          let result = await iterator.next();
          while (!result.done) {
            yield result.value;
            result = await iterator.next();
          }
          exhausted = true;
        } finally {
          if (!exhausted) {
            await closeAsyncIterator(iterator);
          }
        }
      },
    },
  };
}

async function closeAsyncIterator(
  iterator: AsyncIterator<Record<string, unknown>>,
): Promise<void> {
  try {
    await iterator.return?.();
  } catch {
    // Cleanup must not replace the provider failure or client cancellation.
  }
}

export async function executeNonStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  primary: ProviderChoice;
  primaryRetries: number;
  resolveFallback: ResolveFallbackChoice;
  reporter: RoutedRuntimeReporter;
  protocol: RoutedProtocol;
  startedCompletion?: StartedCompletion;
  reportBarrier?: Promise<unknown>;
}): Promise<Response> {
  const result = await completeNonStreaming(args);
  return Response.json(result.responseBody, { headers: result.choice.execution.headers });
}

export async function completeNonStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  primary: ProviderChoice;
  primaryRetries: number;
  resolveFallback: ResolveFallbackChoice;
  reporter: RoutedRuntimeReporter;
  protocol: RoutedProtocol;
  startedCompletion?: StartedCompletion;
  reportBarrier?: Promise<unknown>;
}): Promise<CompletedNonStreamingExecution> {
  const result = await completeWithRetries(args);
  args.reporter.attachServingDecision(result.choice.decision);
  if (!result.completion) {
    args.reporter.reportProviderOutcome({
      status: "provider_error",
      message: result.failure,
      providerLatencyMs: result.providerLatencyMs,
    });
    throw new HttpError(
      502,
      providerErrorMessage(result.failure),
      "provider_execution_failed",
    );
  }

  const { completion, choice } = result;
  const output = piMessageToInteractionOutput(
    completion.message,
    completion.source,
    args.interaction,
  );
  const responseBody = args.protocol.responseBody({
    id: args.requestId,
    model: choice.execution.model,
    output,
    request: args.interaction,
    routing: choice.decision,
    conversationId: choice.execution.conversationId,
  });
  // Settle the speculative selector before reporting, mirroring the stream
  // path: the report builds the prefix entry, whose next_model must carry
  // the selector's next-turn choice (and its trace), not the speculative
  // serving pick that happened to win the provider race.
  let reportBarrierError: unknown;
  if (args.reportBarrier) {
    try {
      await args.reportBarrier;
    } catch (error) {
      reportBarrierError = error;
    }
  }
  args.reporter.reportProviderOutcome({
    status: "completed",
    output,
    responseBody,
    providerLatencyMs: result.providerLatencyMs,
  });
  // Every turn — speculative or not — holds its response on the fast
  // prefix-state write, so an immediate continuation always resolves this
  // turn's entry. Bounded by PREFIX_STATE_WRITE_WAIT_MS.
  await args.reporter.waitForPrefixEntryWrite();
  return {
    choice,
    output,
    responseBody,
    ...(reportBarrierError === undefined ? {} : { reportBarrierError }),
  };
}

type CompletionRetryResult = {
  choice: ProviderChoice;
  providerLatencyMs: number;
} & (
  | { completion: CompletedProviderCall; failure?: never }
  | { completion: null; failure: Record<string, unknown> }
);

async function completeWithRetries(args: {
  interaction: InteractionRequest;
  primary: ProviderChoice;
  primaryRetries: number;
  resolveFallback: ResolveFallbackChoice;
  reporter: RoutedRuntimeReporter;
  startedCompletion?: StartedCompletion;
}): Promise<CompletionRetryResult> {
  const primaryResult = await completeChoiceWithRetries({
    interaction: args.interaction,
    choice: args.primary,
    retries: args.primaryRetries,
    reporter: args.reporter,
    startedCompletion: args.startedCompletion,
  });
  if (primaryResult.completion) {
    return primaryResult;
  }

  const fallback = await args.resolveFallback();
  if (!fallback) {
    return primaryResult;
  }

  const fallbackResult = await completeChoiceWithRetries({
    interaction: args.interaction,
    choice: fallback,
    retries: args.primaryRetries,
    reporter: args.reporter,
  });
  return {
    ...fallbackResult,
    providerLatencyMs:
      primaryResult.providerLatencyMs + fallbackResult.providerLatencyMs,
  };
}

async function completeChoiceWithRetries(args: {
  interaction: InteractionRequest;
  choice: ProviderChoice;
  retries: number;
  reporter: RoutedRuntimeReporter;
  startedCompletion?: StartedCompletion;
}): Promise<CompletionRetryResult> {
  let providerLatencyMs = 0;
  let lastFailure = providerFailureFromCaught("Provider request failed.");
  for (let attempt = 1; attempt <= args.retries + 1; attempt += 1) {
    const startedAt = Date.now();
    let completion: CompletedProviderCall | null = null;
    try {
      completion =
        attempt === 1 && args.startedCompletion
          ? await args.startedCompletion.promise
          : await completeProvider({
              interaction: args.interaction,
              execution: args.choice.execution,
            });
      providerLatencyMs += completion.providerLatencyMs;
      if (!providerFailed(completion.message)) {
        if (
          args.choice.execution.usageContext &&
          hasUsage(completion.message)
        ) {
          await reportRoutingUsage(
            {
              ...args.choice.execution.usageContext,
              startedAt: completion.providerStartedAt,
            },
            completion.message,
          );
        }
        args.reporter.recordProviderAttempt({
          model: args.choice.decision.selectedModel,
          reasoning_effort: args.choice.decision.reasoningEffort,
          role: args.choice.role,
          attempt,
          outcome: "completed",
        });
        return { choice: args.choice, completion, providerLatencyMs };
      }
      lastFailure = completion.message;
    } catch (error) {
      providerLatencyMs += Date.now() - startedAt;
      lastFailure = scrubProviderMessage(
        providerFailureFromCaught(error),
        args.choice.execution.auth,
      );
    }

    args.reporter.recordProviderAttempt({
      model: args.choice.decision.selectedModel,
      reasoning_effort: args.choice.decision.reasoningEffort,
      role: args.choice.role,
      attempt,
      outcome: "error",
    });
    if (isPromptPolicyRejection(lastFailure)) break;
  }
  return {
    choice: args.choice,
    completion: null,
    failure: lastFailure,
    providerLatencyMs,
  };
}

export async function prepareStreamingExecution(args: {
  interaction: InteractionRequest;
  primary: ProviderChoice;
  primaryRetries: number;
  resolveFallback: ResolveFallbackChoice;
  reporter: RoutedRuntimeReporter;
  startedStream?: StartedStream;
  initialError?: unknown;
}): Promise<PreparedStreamExecution> {
  const primaryResult = await prepareChoiceStream({
    interaction: args.interaction,
    choice: args.primary,
    retries: args.primaryRetries,
    reporter: args.reporter,
    startedStream: args.startedStream,
    initialError: args.initialError,
  });
  if (primaryResult.started) {
    return primaryResult;
  }

  const fallback = await args.resolveFallback();
  if (!fallback) {
    args.reporter.attachServingDecision(args.primary.decision);
    throw new HttpError(
      502,
      providerErrorMessage(primaryResult.failure),
      "provider_execution_failed",
    );
  }

  const fallbackResult = await prepareChoiceStream({
    interaction: args.interaction,
    choice: fallback,
    retries: args.primaryRetries,
    reporter: args.reporter,
  });
  const failedSetupLatencyMs =
    primaryResult.failedSetupLatencyMs + fallbackResult.failedSetupLatencyMs;
  if (fallbackResult.started) {
    return { ...fallbackResult, failedSetupLatencyMs };
  }

  args.reporter.attachServingDecision(fallback.decision);
  throw new HttpError(
    502,
    providerErrorMessage(fallbackResult.failure),
    "provider_execution_failed",
  );
}

type StreamSetupAttemptResult = {
  choice: ProviderChoice;
  failedSetupLatencyMs: number;
} & (
  | { started: StartedStream; attempt: number; failure?: never }
  | { started: null; attempt?: never; failure: Record<string, unknown> }
);

async function prepareChoiceStream(args: {
  interaction: InteractionRequest;
  choice: ProviderChoice;
  retries: number;
  reporter: RoutedRuntimeReporter;
  startedStream?: StartedStream;
  initialError?: unknown;
}): Promise<StreamSetupAttemptResult> {
  let failedSetupLatencyMs = 0;
  let lastFailure = providerFailureFromCaught("Provider request failed.");
  for (let attempt = 1; attempt <= args.retries + 1; attempt += 1) {
    const startedAt = Date.now();
    try {
      if (attempt === 1 && args.initialError !== undefined) {
        throw args.initialError;
      }
      const started =
        attempt === 1 && args.startedStream
          ? args.startedStream
          : await startProviderStream({
              interaction: args.interaction,
              execution: args.choice.execution,
            });
      // Prime every stream before committing: the prime peeks at the first
      // provider event to catch connection errors inside the retry loop.
      // Speculative streams are also primed here (not inside
      // startProviderStream) so the selector is never delayed.
      const primed = await primeProviderStream(started.providerStream.events);
      if (primed.outcome === "error") {
        throw primed.error;
      }
      return {
        choice: args.choice,
        started: {
          providerStartedMs: started.providerStartedMs,
          providerStream: {
            events: primed.events,
            source: started.providerStream.source,
          },
        },
        attempt,
        failedSetupLatencyMs,
      };
    } catch (error) {
      lastFailure = scrubProviderMessage(
        providerFailureFromCaught(error),
        args.choice.execution.auth,
      );
      failedSetupLatencyMs += Date.now() - startedAt;
      args.reporter.recordProviderAttempt({
        model: args.choice.decision.selectedModel,
        reasoning_effort: args.choice.decision.reasoningEffort,
        role: args.choice.role,
        attempt,
        outcome: "error",
      });
      if (isPromptPolicyRejection(lastFailure)) break;
    }
  }
  return {
    choice: args.choice,
    started: null,
    failure: lastFailure,
    failedSetupLatencyMs,
  };
}

export async function executeStreaming(args: {
  requestId: string;
  interaction: InteractionRequest;
  choice: ProviderChoice;
  reporter: RoutedRuntimeReporter;
  protocol: RoutedProtocol;
  startedStream: StartedStream;
  attempt: number;
  failedSetupLatencyMs: number;
  reportBarrier?: Promise<unknown>;
}): Promise<Response> {
  const { execution } = args.choice;
  const started = args.startedStream;
  args.reporter.attachServingDecision(args.choice.decision);
  let settled = false;
  const finalize = async (
    outcome: ProviderStreamOutcome,
    holdClose: boolean,
  ): Promise<void> => {
    if (settled) return;
    settled = true;
    if (args.reportBarrier) await args.reportBarrier;
    reportStreamOutcome({
      outcome,
      requestId: args.requestId,
      interaction: args.interaction,
      decision: args.choice.decision,
      execution,
      reporter: args.reporter,
      protocol: args.protocol,
      providerLatencyMs:
        args.failedSetupLatencyMs + Date.now() - started.providerStartedMs,
      role: args.choice.role,
      attempt: args.attempt,
    });
    // Terminal barrier for every turn: the stream's [DONE]/EOF is held
    // until the fast prefix-state write settles, so an immediate
    // continuation always resolves this turn's entry. The cancel path
    // (onFinal) cannot hold anything — the client is already gone.
    if (holdClose) await args.reporter.waitForPrefixEntryWrite();
  };
  return new Response(
    args.protocol.streamBody({
      id: args.requestId,
      model: execution.model,
      routing: args.choice.decision,
      events: started.providerStream.events,
      source: started.providerStream.source,
      request: args.interaction,
      conversationId: execution.conversationId,
      beforeClose: (outcome) => finalize(outcome, true),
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
  reporter: RoutedRuntimeReporter;
  protocol: RoutedProtocol;
  providerLatencyMs: number;
  role: "primary" | "fallback";
  attempt: number;
}): void {
  if (args.outcome.status === "completed") {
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
      output: args.outcome.output,
      request: args.interaction,
      routing: args.decision,
      conversationId: args.execution.conversationId,
    });
    args.reporter.reportProviderOutcome({
      status: "completed",
      output: args.outcome.output,
      responseBody,
      providerLatencyMs: args.providerLatencyMs,
    });
    if (args.execution.usageContext) {
      void reportRoutingUsage(args.execution.usageContext, args.outcome.message);
    }
    return;
  }
  if (args.outcome.status === "provider_error") {
    args.reporter.recordProviderAttempt({
      model: args.decision.selectedModel,
      reasoning_effort: args.decision.reasoningEffort,
      role: args.role,
      attempt: args.attempt,
      outcome: "terminal_error",
    });
    args.reporter.reportProviderOutcome({
      status: "provider_error",
      message: args.outcome.message,
      providerLatencyMs: args.providerLatencyMs,
    });
    return;
  }
  args.reporter.reportProviderOutcome({
    status: "aborted",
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

function hasUsage(message: Record<string, unknown>): boolean {
  return (
    typeof message.usage === "object" &&
    message.usage !== null &&
    !Array.isArray(message.usage)
  );
}

function isPromptPolicyRejection(message: Record<string, unknown>): boolean {
  const text = providerErrorMessage(message).toLowerCase();
  return text.includes("invalid prompt") && text.includes("usage policy");
}

function providerErrorMessage(message: Record<string, unknown>): string {
  return typeof message.errorMessage === "string" && message.errorMessage.trim()
    ? scrubSecrets(message.errorMessage)
    : "Provider request failed.";
}

function providerSecrets(auth: ProviderAuth): string[] {
  if (auth.type === "bearer") return [auth.apiKey];
  return [
    auth.access_key_id,
    auth.secret_access_key,
    ...(auth.session_token ? [auth.session_token] : []),
  ];
}

function scrubProviderMessage(
  message: Record<string, unknown>,
  auth: ProviderAuth,
): Record<string, unknown> {
  return scrubSecretValues(message, providerSecrets(auth)) as Record<
    string,
    unknown
  >;
}

function scrubProviderEvents(
  events: AsyncIterable<Record<string, unknown>>,
  auth: ProviderAuth,
): AsyncIterable<Record<string, unknown>> {
  return {
    async *[Symbol.asyncIterator]() {
      for await (const event of events) {
        yield scrubProviderMessage(event, auth);
      }
    },
  };
}

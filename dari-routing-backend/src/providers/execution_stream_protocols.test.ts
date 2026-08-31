import { expect, test } from "bun:test";
import type {
  Provider,
  RoutingDecision,
} from "@mupt-ai/dari-router/policy-engine";

import type {
  InteractionRequest,
  ProviderIdentity,
} from "../interaction/types";
import { anthropicMessagesResponse } from "../protocol/output/anthropic_messages";
import { anthropicMessagesSseStream } from "../protocol/output/anthropic_messages_stream";
import {
  chatCompletionResponse,
  chatCompletionsSseStream,
} from "../protocol/output/chat_completions";
import { openAIResponsesResponse } from "../protocol/output/openai_responses";
import { openAIResponsesSseStream } from "../protocol/output/openai_responses_stream";
import type { ProviderStreamOutcome } from "../runtime/provider_stream_outcome";
import {
  settleReportBarrier,
  type ReportBarrier,
} from "../runtime/report_barrier";
import type { RoutedProtocol } from "../runtime/routed_protocol";
import type {
  ReportableProviderOutcome,
  RoutedRuntimeReporter,
} from "../runtime/runtime_reporter";
import { drainBackgroundTelemetry } from "../telemetry/background";
import {
  executeStreaming,
  type ProviderChoice,
} from "./execution";

const protocolCases: ProtocolCase[] = [
  {
    name: "OpenAI Chat",
    model: "openai/gpt-4.1-mini",
    provider: "openai",
    source: {
      provider: "openai",
      api: "openai-responses",
      model: "gpt-4.1-mini",
    },
    request: {
      sourceProtocol: "openai_chat",
      items: [],
      tools: [],
      generation: {},
      stream: true,
    },
    responseBody: chatCompletionResponse,
    streamBody: chatCompletionsSseStream,
    terminalMarker: "data: [DONE]",
  },
  {
    name: "OpenAI Responses",
    model: "openai/gpt-4.1-mini",
    provider: "openai",
    source: {
      provider: "openai",
      api: "openai-responses",
      model: "gpt-4.1-mini",
    },
    request: {
      sourceProtocol: "openai_responses",
      items: [],
      tools: [],
      generation: {},
      parallelToolCalls: false,
      stream: true,
    },
    responseBody: openAIResponsesResponse,
    streamBody: openAIResponsesSseStream,
    terminalMarker: "event: response.completed",
  },
  {
    name: "Anthropic Messages",
    model: "anthropic/claude-sonnet-4-6",
    provider: "anthropic",
    source: {
      provider: "anthropic",
      api: "anthropic-messages",
      model: "claude-sonnet-4-6",
    },
    request: {
      sourceProtocol: "anthropic_messages",
      items: [],
      tools: [],
      generation: { maxOutputTokens: 1024 },
      stream: true,
    },
    responseBody: anthropicMessagesResponse,
    streamBody: anthropicMessagesSseStream,
    terminalMarker: "event: message_stop",
  },
];

for (const protocolCase of protocolCases) {
  test(`${protocolCase.name} holds its terminal event for rejected-barrier reporting and one delayed usage POST`, async () => {
    const fetchRelease = deferred<void>();
    const fetchStarted = deferred<void>();
    const fetchCalls: string[] = [];
    const restoreFetch = installManagedUsageFetch(async (input) => {
      fetchCalls.push(String(input));
      fetchStarted.resolve();
      await fetchRelease.promise;
      return Response.json({ event_id: "cost_1" });
    });
    const unhandled = captureUnhandledRejections();
    const callbacks = callbackCounts();
    const reporter = reporterCounts();

    try {
      const response = await executeStreaming(
        streamingArgs({
          protocolCase,
          events: duplicateCompletedEvents(protocolCase.source),
          reporter: countingReporter(reporter),
          protocol: observedProtocol(protocolCase, callbacks),
          reportBarrier: settleReportBarrier(
            Promise.reject(new Error("selector report failed")),
          ),
        }),
      );
      let bodySettled = false;
      const body = response.text().then((text) => {
        bodySettled = true;
        return text;
      });

      await fetchStarted.promise;
      await Bun.sleep(0);
      expect(bodySettled).toBe(false);
      expect(callbacks.beforeClose).toEqual(["completed"]);
      expect(callbacks.onFinal).toEqual([]);
      expect(reporter.providerAttempts).toBe(1);
      expect(reporter.providerOutcomes).toEqual(["completed"]);
      expect(fetchCalls).toHaveLength(1);

      fetchRelease.resolve();
      const text = await body;
      await drainBackgroundTelemetry();
      await Bun.sleep(0);

      expect(occurrences(text, protocolCase.terminalMarker)).toBe(1);
      expect(callbacks.beforeClose).toEqual(["completed"]);
      expect(callbacks.onFinal).toEqual(["completed"]);
      expect(reporter.servingDecisions).toBe(1);
      expect(reporter.providerAttempts).toBe(1);
      expect(reporter.providerOutcomes).toEqual(["completed"]);
      expect(reporter.prefixWaits).toBe(1);
      expect(fetchCalls).toHaveLength(1);
      expect(unhandled.reasons).toEqual([]);
    } finally {
      fetchRelease.resolve();
      await drainBackgroundTelemetry();
      unhandled.stop();
      restoreFetch();
    }
  });

  test(`${protocolCase.name} reports an early client cancel once as aborted and never bills it`, async () => {
    const providerRelease = deferred<void>();
    const providerWaiting = deferred<void>();
    const providerFinished = deferred<void>();
    let fetchCalls = 0;
    const restoreFetch = installManagedUsageFetch(async () => {
      fetchCalls += 1;
      return Response.json({ event_id: "unexpected" });
    });
    const callbacks = callbackCounts();
    const reporter = reporterCounts();
    const events = (async function* () {
      try {
        providerWaiting.resolve();
        await providerRelease.promise;
        yield completedEvent(protocolCase.source);
      } finally {
        providerFinished.resolve();
      }
    })();

    try {
      const response = await executeStreaming(
        streamingArgs({
          protocolCase,
          events,
          reporter: countingReporter(reporter),
          protocol: observedProtocol(protocolCase, callbacks),
        }),
      );
      const reader = response.body?.getReader();
      if (!reader) throw new Error("Expected a streaming response body.");

      await providerWaiting.promise;
      await reader.cancel();
      await drainBackgroundTelemetry();

      expect(callbacks.beforeClose).toEqual([]);
      expect(callbacks.onFinal).toEqual(["aborted"]);
      expect(reporter.providerAttempts).toBe(0);
      expect(reporter.providerOutcomes).toEqual(["aborted"]);
      expect(reporter.prefixWaits).toBe(0);
      expect(fetchCalls).toBe(0);

      providerRelease.resolve();
      await providerFinished.promise;
      await Bun.sleep(0);
      expect(callbacks.beforeClose).toEqual([]);
      expect(callbacks.onFinal).toEqual(["aborted"]);
      expect(reporter.providerOutcomes).toEqual(["aborted"]);
      expect(fetchCalls).toBe(0);
    } finally {
      providerRelease.resolve();
      await drainBackgroundTelemetry();
      restoreFetch();
    }
  });

  test(`${protocolCase.name} coalesces beforeClose with a cancel after provider completion`, async () => {
    const fetchRelease = deferred<void>();
    const fetchStarted = deferred<void>();
    let fetchCalls = 0;
    const restoreFetch = installManagedUsageFetch(async () => {
      fetchCalls += 1;
      fetchStarted.resolve();
      await fetchRelease.promise;
      return Response.json({ event_id: "cost_1" });
    });
    const callbacks = callbackCounts();
    const reporter = reporterCounts();

    try {
      const response = await executeStreaming(
        streamingArgs({
          protocolCase,
          events: duplicateCompletedEvents(protocolCase.source),
          reporter: countingReporter(reporter),
          protocol: observedProtocol(protocolCase, callbacks),
        }),
      );
      const reader = response.body?.getReader();
      if (!reader) throw new Error("Expected a streaming response body.");

      await fetchStarted.promise;
      expect(callbacks.beforeClose).toEqual(["completed"]);
      expect(callbacks.onFinal).toEqual([]);
      await reader.cancel();
      expect(callbacks.onFinal).toEqual(["completed"]);

      let drained = false;
      const draining = drainBackgroundTelemetry().then(() => {
        drained = true;
      });
      await Bun.sleep(0);
      expect(drained).toBe(false);

      fetchRelease.resolve();
      await draining;
      await Bun.sleep(0);

      expect(callbacks.beforeClose).toEqual(["completed"]);
      expect(callbacks.onFinal).toEqual(["completed"]);
      expect(reporter.providerAttempts).toBe(1);
      expect(reporter.providerOutcomes).toEqual(["completed"]);
      expect(reporter.prefixWaits).toBe(1);
      expect(fetchCalls).toBe(1);
    } finally {
      fetchRelease.resolve();
      await drainBackgroundTelemetry();
      restoreFetch();
    }
  });

  test(`${protocolCase.name} still closes exactly once when the managed usage POST rejects`, async () => {
    let fetchCalls = 0;
    const restoreFetch = installManagedUsageFetch(async () => {
      fetchCalls += 1;
      throw new Error("control plane unavailable");
    });
    const originalConsoleError = console.error;
    const loggedErrors: unknown[][] = [];
    console.error = (...args: unknown[]) => {
      loggedErrors.push(args);
    };
    const unhandled = captureUnhandledRejections();
    const callbacks = callbackCounts();
    const reporter = reporterCounts();

    try {
      const response = await executeStreaming(
        streamingArgs({
          protocolCase,
          events: duplicateCompletedEvents(protocolCase.source),
          reporter: countingReporter(reporter),
          protocol: observedProtocol(protocolCase, callbacks),
        }),
      );
      const text = await response.text();
      await drainBackgroundTelemetry();
      await Bun.sleep(0);

      expect(occurrences(text, protocolCase.terminalMarker)).toBe(1);
      expect(callbacks.beforeClose).toEqual(["completed"]);
      expect(callbacks.onFinal).toEqual(["completed"]);
      expect(reporter.providerAttempts).toBe(1);
      expect(reporter.providerOutcomes).toEqual(["completed"]);
      expect(reporter.prefixWaits).toBe(1);
      expect(fetchCalls).toBe(1);
      expect(
        loggedErrors.filter(
          ([message]) => message === "Routing usage not recorded.",
        ),
      ).toHaveLength(1);
      expect(unhandled.reasons).toEqual([]);
    } finally {
      await drainBackgroundTelemetry();
      unhandled.stop();
      console.error = originalConsoleError;
      restoreFetch();
    }
  });
}

type ProtocolCase = {
  name: string;
  model: string;
  provider: Provider;
  source: ProviderIdentity;
  request: InteractionRequest;
  responseBody: RoutedProtocol["responseBody"];
  streamBody: RoutedProtocol["streamBody"];
  terminalMarker: string;
};

type CallbackCounts = {
  beforeClose: ProviderStreamOutcome["status"][];
  onFinal: ProviderStreamOutcome["status"][];
};

type ReporterCounts = {
  servingDecisions: number;
  providerAttempts: number;
  providerOutcomes: ReportableProviderOutcome["status"][];
  prefixWaits: number;
};

function callbackCounts(): CallbackCounts {
  return { beforeClose: [], onFinal: [] };
}

function reporterCounts(): ReporterCounts {
  return {
    servingDecisions: 0,
    providerAttempts: 0,
    providerOutcomes: [],
    prefixWaits: 0,
  };
}

function observedProtocol(
  protocolCase: ProtocolCase,
  counts: CallbackCounts,
): RoutedProtocol {
  return {
    responseBody: protocolCase.responseBody,
    streamBody: (args) =>
      protocolCase.streamBody({
        ...args,
        beforeClose: (outcome) => {
          counts.beforeClose.push(outcome.status);
          return args.beforeClose?.(outcome);
        },
        onFinal: (outcome) => {
          counts.onFinal.push(outcome.status);
          args.onFinal?.(outcome);
        },
      }),
  };
}

function countingReporter(counts: ReporterCounts): RoutedRuntimeReporter {
  return {
    attachSelectorRun() {},
    attachSpeculativeSelectorRun() {},
    attachDecision() {},
    attachFallbackDecision() {},
    attachServingDecision() {
      counts.servingDecisions += 1;
    },
    attachConversationTitle() {},
    recordProviderAttempt() {
      counts.providerAttempts += 1;
    },
    attachDecisionDetails() {},
    attachAdoptedSelectorOutput() {},
    async waitForPrefixEntryWrite() {
      counts.prefixWaits += 1;
    },
    reportSelectorFailure() {},
    reportFailure() {},
    reportProviderOutcome(outcome) {
      counts.providerOutcomes.push(outcome.status);
    },
  };
}

function streamingArgs(args: {
  protocolCase: ProtocolCase;
  events: AsyncIterable<Record<string, unknown>>;
  reporter: RoutedRuntimeReporter;
  protocol: RoutedProtocol;
  reportBarrier?: ReportBarrier;
}): Parameters<typeof executeStreaming>[0] {
  return {
    requestId: `req_${args.protocolCase.request.sourceProtocol}`,
    interaction: args.protocolCase.request,
    choice: providerChoice(args.protocolCase),
    reporter: args.reporter,
    protocol: args.protocol,
    startedStream: {
      providerStartedMs: Date.now(),
      providerStream: {
        events: args.events,
        source: args.protocolCase.source,
      },
    },
    attempt: 1,
    failedSetupLatencyMs: 0,
    reportBarrier: args.reportBarrier,
  };
}

function providerChoice(protocolCase: ProtocolCase): ProviderChoice {
  const decision: RoutingDecision = {
    selectedModel: protocolCase.model,
    reasoningEffort: "off",
    reason: "test",
  };
  return {
    decision,
    execution: {
      model: protocolCase.model,
      apiKey: "test-key",
      auth: { type: "bearer", apiKey: "test-key" },
      pricing: null,
      config: undefined,
      conversationId: "conv_1",
      sessionId: "conv_1",
      reasoningEffort: "off",
      usageContext: {
        organizationId: "org_1",
        routerId: "rtr_1",
        provider: protocolCase.provider,
        model: protocolCase.model,
        startedAt: new Date("2026-08-31T00:00:00Z"),
      },
      headers: {},
    },
    role: "primary",
  };
}

async function* duplicateCompletedEvents(
  source: ProviderIdentity,
): AsyncIterable<Record<string, unknown>> {
  yield completedEvent(source);
  yield completedEvent(source, "duplicate_response");
}

function completedEvent(
  source: ProviderIdentity,
  responseId = "provider_response",
): Record<string, unknown> {
  return {
    type: "done",
    message: {
      responseId,
      timestamp: 1_750_000_000_000,
      stopReason: "stop",
      usage: {
        input: 4,
        output: 2,
        cacheRead: 1,
        cacheWrite: 0,
        totalTokens: 7,
        cost: {
          input: 0.0004,
          output: 0.0002,
          cacheRead: 0.0001,
          cacheWrite: 0,
          total: 0.0007,
        },
      },
      content: [
        {
          type: "text",
          text: "complete",
          source,
        },
      ],
    },
  };
}

function installManagedUsageFetch(
  implementation: (input: RequestInfo | URL) => Promise<Response>,
): () => void {
  const previousUrl = process.env.DARI_BACKEND_INTERNAL_URL;
  const previousToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  const originalFetch = globalThis.fetch;
  process.env.DARI_BACKEND_INTERNAL_URL = "https://api.internal";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  globalThis.fetch = implementation as typeof fetch;

  return () => {
    globalThis.fetch = originalFetch;
    restoreEnvironment("DARI_BACKEND_INTERNAL_URL", previousUrl);
    restoreEnvironment("DARI_ROUTING_INTERNAL_TOKEN", previousToken);
  };
}

function captureUnhandledRejections(): {
  reasons: unknown[];
  stop: () => void;
} {
  const reasons: unknown[] = [];
  const listener = (reason: unknown) => {
    reasons.push(reason);
  };
  process.on("unhandledRejection", listener);
  return {
    reasons,
    stop: () => process.off("unhandledRejection", listener),
  };
}

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
} {
  let resolve = (_value: T): void => {};
  const promise = new Promise<T>((promiseResolve) => {
    resolve = promiseResolve;
  });
  return { promise, resolve };
}

function occurrences(value: string, target: string): number {
  return value.split(target).length - 1;
}

function restoreEnvironment(name: string, value: string | undefined): void {
  if (value === undefined) {
    delete process.env[name];
  } else {
    process.env[name] = value;
  }
}

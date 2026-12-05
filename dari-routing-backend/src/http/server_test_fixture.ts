import { afterAll, afterEach, beforeEach, expect, mock } from "bun:test";
import { SELECTOR_LEASE_TURNS, type ChatCompletionRequest } from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { interactionPrefixChain } from "@mupt-ai/dari-gateway/context/interaction_fingerprint";
import { interactionOptionsFingerprints } from "@mupt-ai/dari-gateway/context/interaction_fingerprint_format";
import type { InteractionRequest, ProviderIdentity } from "@mupt-ai/dari-gateway/interaction/types";
import { chatCompletionsToInteraction } from "@mupt-ai/dari-gateway/protocol/input/chat_completions";
import type { ProviderCompletion, ProviderEventStream } from "@mupt-ai/dari-gateway/providers/pi";
import type { GatewayPlatform, SessionPin } from "@mupt-ai/dari-gateway/platform/platform";
import type { SelectorBackend } from "@mupt-ai/dari-gateway/strategies/routing";
import { drainBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import type { RoutingIngest } from "../platform/hosted_ingest";
import { parseRoutingRequestReport, parseUsageCostReport } from "../store/routing_report";
import type { HostedSubscriptions } from "../platform/hosted_subscriptions";

export const originalFetch = globalThis.fetch;

export function chatPrefixEvidence(payload: Record<string, unknown>): {
  chain: string[];
  fingerprints: { tool_choice_fp: string; response_format_fp: string };
} {
  const interaction = chatCompletionsToInteraction(
    payload as ChatCompletionRequest,
  );
  return {
    chain: interactionPrefixChain("rtr_managed", interaction, null),
    fingerprints: interactionOptionsFingerprints(interaction),
  };
}
export const testState: {
  providerCalls: Array<{
    model: string;
    apiKey: string;
    // The execution provider and endpoint the call went to.
    provider?: string;
    baseUrl?: string | null;
    pricing?: Record<string, unknown> | null;
    sessionId?: string;
    selectedReasoningEffort?: string;
    request?: InteractionRequest;
    signal?: AbortSignal;
  }>;
  selectorRequests: InteractionRequest[];
  titleRequests: InteractionRequest[];
  selectorResponse: Record<string, unknown>;
  titleResponse: Record<string, unknown>;
  selectorDelayMs: number;
  selectorGate: Promise<void> | null;
  streamGapMsByModel: Record<string, number>;
  providerThrowOnceByModel: Record<string, Error>;
  providerSoftErrorOnceByModel: Set<string>;
  providerSoftErrorMessageOnceByModel: Record<string, string>;
  providerSoftErrorCountByModel: Record<string, number>;
  // Serves this HTTP response through the attempt's fetch (as the provider SDK
  // would) before failing the call with its body text, so response-capture
  // classification runs the way it does against a real provider.
  providerHttpErrorOnceByModel: Record<string, () => Response>;
  subscriptionUnavailableCalls: Array<Record<string, unknown>>;
  subscriptionUsageCalls: Array<Record<string, unknown>>;
  nextSubscription: (payload: Record<string, unknown>) => Record<string, unknown>;
  // The control plane's hold answer: whether another subscription now serves.
  subscriptionHold: (payload: Record<string, unknown>) => { updated: boolean; next_available: boolean };
  providerUsageOverride: Record<string, unknown> | null;
  completionGate: Promise<void> | null;
  // Runs after the completion mock has built its message and before it returns.
  completionBeforeReturn: (() => void) | null;
  usageCalls: Array<{ body: Record<string, unknown> }>;
  streamEvents: ((model: string) => AsyncIterable<Record<string, unknown>>) | null;
  completionResponseOverride: Record<string, unknown> | null;
  modelMetadataById: Record<string, {
    model: Record<string, unknown>;
    supportedThinkingLevels: string[];
  }>;
  ingestPayloads: Array<Record<string, unknown>>;
  privatePayloads: Array<Record<string, unknown>>;
  prefixStatePayloads: Array<Record<string, unknown>>;
  // Delays the fast prefix-state write's mock response, for barrier tests.
  prefixStateDelayMs: number;
  dariBackend: SelectorBackend | null;
  // Makes the default test selector advertise a lease menu, which bypasses
  // the stateless hold so a router with a previous decision reaches the
  // selector (and speculates) on every turn, like the production policy.
  selectorNegotiatesLeases: boolean;
  jevRequests: Array<{ questions: Record<string, unknown> }>;
  jevResponse: ((body: { questions: Record<string, unknown> }) => Record<string, unknown>) | null;
  titleUpdates: Array<{ requestId: string; title: string }>;
  titleEligibilityRequests: Array<{
    requestId: string;
    trigger: string;
  }>;
  titleEligibilityResponse: { generation: "initial" | "refresh" | null };
  titleUpdateStatus: number;
} = {
  providerCalls: [],
  selectorRequests: [],
  titleRequests: [],
  selectorResponse: {},
  titleResponse: {},
  selectorDelayMs: 0,
  selectorGate: null,
  streamGapMsByModel: {},
  providerThrowOnceByModel: {},
  providerSoftErrorOnceByModel: new Set(),
  providerSoftErrorMessageOnceByModel: {},
  providerSoftErrorCountByModel: {},
  providerHttpErrorOnceByModel: {},
  subscriptionUnavailableCalls: [],
  subscriptionUsageCalls: [],
  nextSubscription: () => ({}),
  subscriptionHold: () => ({ updated: true, next_available: false }),
  providerUsageOverride: null,
  completionGate: null,
  completionBeforeReturn: null,
  usageCalls: [],
  streamEvents: null,
  completionResponseOverride: null,
  modelMetadataById: {},
  ingestPayloads: [],
  privatePayloads: [],
  prefixStatePayloads: [],
  prefixStateDelayMs: 0,
  dariBackend: null,
  selectorNegotiatesLeases: false,
  jevRequests: [],
  jevResponse: null,
  titleUpdates: [],
  titleEligibilityRequests: [],
  titleEligibilityResponse: { generation: "initial" },
  titleUpdateStatus: 200,
};

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

type ProviderMockArgs = {
  model: string;
  apiKey: string;
  config?: { provider?: string; base_url?: string | null };
  endpoint?: { baseUrl?: string };
  pricing?: Record<string, unknown> | null;
  request: InteractionRequest;
  sessionId?: string;
  selectedReasoningEffort?: string;
  signal?: AbortSignal;
  fetch?: (input: string | URL | Request, init?: RequestInit) => Promise<Response>;
};

async function providerHttpErrorMessage(args: ProviderMockArgs): Promise<string | null> {
  const respond = testState.providerHttpErrorOnceByModel[args.model];
  if (respond === undefined) return null;
  delete testState.providerHttpErrorOnceByModel[args.model];
  const original = globalThis.fetch;
  globalThis.fetch = (async () => respond()) as unknown as typeof globalThis.fetch;
  try {
    const response = await (args.fetch ?? globalThis.fetch)("https://provider.test/v1");
    return `${response.status} ${await response.text()}`;
  } finally {
    globalThis.fetch = original;
  }
}

async function completeProviderMock(args: ProviderMockArgs): Promise<ProviderCompletion> {
  const request = args.request;
  const isTitleRequest = request.responseFormat?.type === "json_schema"
    && request.responseFormat.name === "conversation_title";
  if (isTitleRequest) {
    testState.titleRequests.push(request);
    return {
      message: testState.titleResponse,
      source: mockProviderSource(args.model),
    };
  }

  testState.providerCalls.push({
    model: args.model,
    apiKey: args.apiKey,
    provider: args.config?.provider,
    baseUrl: args.endpoint?.baseUrl ?? args.config?.base_url,
    pricing: args.pricing,
    sessionId: args.sessionId,
    selectedReasoningEffort: args.selectedReasoningEffort,
    request,
    signal: args.signal,
  });
  let message: Record<string, unknown>;
  if (args.apiKey === "sk-fail") {
    message = {
      stopReason: "error",
      errorMessage: "401 invalid x-api-key sk-verysecretkey9876 provided",
      content: [],
    };
  } else if (args.apiKey === "sk-selector") {
    testState.selectorRequests.push(request);
    if (testState.selectorGate) await testState.selectorGate;
    if (testState.selectorDelayMs > 0) await sleep(testState.selectorDelayMs);
    message = testState.selectorResponse;
  } else {
    if (testState.completionGate) {
      await waitForCompletionOrAbort(testState.completionGate, args.signal);
    }
    const providerError = testState.providerThrowOnceByModel[args.model];
    if (providerError) {
      delete testState.providerThrowOnceByModel[args.model];
      throw providerError;
    }
    const httpErrorMessage = await providerHttpErrorMessage(args);
    if (httpErrorMessage !== null) {
      return {
        message: { stopReason: "error", errorMessage: httpErrorMessage, content: [] },
        source: mockProviderSource(args.model),
      };
    }
    if (testState.providerSoftErrorOnceByModel.delete(args.model)) {
      return {
        message: {
          stopReason: "error",
          errorMessage: "transient soft provider failure",
          content: [],
        },
        source: mockProviderSource(args.model),
      };
    }
    const softErrorMessage = testState.providerSoftErrorMessageOnceByModel[args.model];
    if (softErrorMessage !== undefined) {
      delete testState.providerSoftErrorMessageOnceByModel[args.model];
      return {
        message: { stopReason: "error", errorMessage: softErrorMessage, content: [] },
        source: mockProviderSource(args.model),
      };
    }
    const softErrorCount = testState.providerSoftErrorCountByModel[args.model] ?? 0;
    if (softErrorCount > 0) {
      testState.providerSoftErrorCountByModel[args.model] = softErrorCount - 1;
      return {
        message: {
          stopReason: "error",
          errorMessage: "transient soft provider failure",
          content: [],
        },
        source: mockProviderSource(args.model),
      };
    }
    message = testState.completionResponseOverride ?? {
      stopReason: "stop",
      timestamp: 1_700_000_000_000,
      responseId: "resp_provider_1",
      usage:
        testState.providerUsageOverride ?? {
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
      content: [{ type: "text", text: "hello" }],
    };
    testState.completionBeforeReturn?.();
  }
  return { message, source: mockProviderSource(args.model) };
}

async function streamProviderMock(args: ProviderMockArgs): Promise<ProviderEventStream> {
  testState.providerCalls.push({
    model: args.model,
    apiKey: args.apiKey,
    provider: args.config?.provider,
    baseUrl: args.endpoint?.baseUrl ?? args.config?.base_url,
    pricing: args.pricing,
    sessionId: args.sessionId,
    selectedReasoningEffort: args.selectedReasoningEffort,
    request: args.request,
    signal: args.signal,
  });
  const providerError = testState.providerThrowOnceByModel[args.model];
  if (providerError) {
    delete testState.providerThrowOnceByModel[args.model];
    throw providerError;
  }
  const httpErrorMessage = await providerHttpErrorMessage(args);
  if (httpErrorMessage !== null) throw new Error(httpErrorMessage);
  const events = testState.streamEvents ? testState.streamEvents(args.model) : defaultStreamEvents(args.model);
  return {
    events: abortableProviderEvents(events, args.signal),
    source: mockProviderSource(args.model),
  };
}

function waitForCompletionOrAbort(
  completion: Promise<void>,
  signal: AbortSignal | undefined,
): Promise<void> {
  if (signal === undefined) return completion;
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
    void completion.then(
      () => {
        signal.removeEventListener("abort", abort);
        resolve();
      },
      (error) => {
        signal.removeEventListener("abort", abort);
        reject(error);
      },
    );
  });
}

function abortableProviderEvents(
  events: AsyncIterable<Record<string, unknown>>,
  signal: AbortSignal | undefined,
): AsyncIterable<Record<string, unknown>> {
  if (signal === undefined) return events;
  return {
    [Symbol.asyncIterator]() {
      const iterator = events[Symbol.asyncIterator]();
      let closePromise: Promise<IteratorResult<Record<string, unknown>>> | undefined;
      const detachAbort = () => signal.removeEventListener("abort", abort);
      const close = (
        value?: unknown,
      ): Promise<IteratorResult<Record<string, unknown>>> => {
        if (closePromise) return closePromise;
        const terminal: IteratorResult<Record<string, unknown>> = {
          done: true,
          value: undefined,
        };
        closePromise = Promise.resolve(
          iterator.return?.(value) ?? terminal,
        ).finally(detachAbort);
        return closePromise;
      };
      const abort = () => {
        void close().catch(() => undefined);
      };
      if (signal.aborted) abort();
      else signal.addEventListener("abort", abort, { once: true });
      return {
        async next() {
          const result = await nextProviderEventOrAbort(iterator.next(), signal);
          if (result.done) detachAbort();
          return result;
        },
        return: close,
      };
    },
  };
}

function nextProviderEventOrAbort<T>(
  next: Promise<IteratorResult<T>>,
  signal: AbortSignal,
): Promise<IteratorResult<T>> {
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
    void next.then(
      (result) => {
        signal.removeEventListener("abort", abort);
        resolve(result);
      },
      (error) => {
        signal.removeEventListener("abort", abort);
        reject(error);
      },
    );
  });
}

function defaultStreamEvents(model: string): AsyncIterable<Record<string, unknown>> {
  const gapMs = testState.streamGapMsByModel[model] ?? 0;
  return {
    async *[Symbol.asyncIterator]() {
      yield { type: "text_delta", contentIndex: 0, delta: "hel" };
      if (gapMs > 0) await sleep(gapMs);
      yield { type: "text_delta", contentIndex: 0, delta: "lo" };
      yield {
        type: "done",
        message: { stopReason: "stop", usage: { input: 4, output: 2, totalTokens: 6 } },
      };
    },
  };
}

function mockProviderSource(model: string): ProviderIdentity {
  const configured = testState.modelMetadataById[model]?.model;
  const provider = typeof configured?.provider === "string" ? configured.provider : model.split("/", 1)[0];
  const nativeModel = typeof configured?.id === "string" ? configured.id : model.split("/").slice(1).join("/") || model;
  const api = typeof configured?.api === "string" ? configured.api : provider === "openai" ? "openai-responses" : "openai-completions";
  return { provider, api, model: nativeModel };
}

mock.module("@mupt-ai/dari-gateway/providers/pi", () => ({
  completeInteractionModel: completeProviderMock,
  streamInteractionModel: streamProviderMock,
  // Hosted routers price every model explicitly; no Pi catalog fallback.
  registeredModelPrice: () => null,
  modelContextWindow: (modelId: string) => (modelId === "deepseek-ai/DeepSeek-V4-Pro-0813" ? 131000 : 128000),
  modelMetadataLookup: (configs?: Record<string, Record<string, unknown>>) => (modelId: string) => {
    const source = mockProviderSource(modelId);
    const config = configs?.[modelId];
    const provider = typeof config?.provider === "string" ? config.provider : source.provider;
    const api = typeof config?.api === "string" ? config.api : source.api;
    const configuredLevels = config?.supported_thinking_levels;
    return testState.modelMetadataById[modelId] ?? {
      model: { id: source.model, provider, api, reasoning: false },
      supportedThinkingLevels: Array.isArray(configuredLevels)
        ? configuredLevels
        : ["off", "minimal", "low", "medium", "high", "xhigh"],
    };
  },
}));

const { createLlmSelectorBackend } = await import("@mupt-ai/dari-gateway/strategies/routing");
const { createHostedPlatform, hostedReporting, hostedResolveRouter } = await import("../platform/hosted_platform");
const { resolveOverFetch, TEST_RESOLVE_ORIGIN } = await import("../platform/resolve_test_support");
const {
  createRequestHandler,
  startServer: startServerWithBackend,
} = await import("./server");
mock.restore();

// The request log and billing as the tests record them, in place of the
// control plane's database. Every report must pass the stored contract.
const testIngest: RoutingIngest = {
  async recordUsage(payload) {
    parseUsageCostReport(payload);
    testState.usageCalls.push({ body: payload as Record<string, unknown> });
    return "cost_1";
  },
  async recordRequest(payload) {
    parseRoutingRequestReport(payload);
    testState.ingestPayloads.push(payload as Record<string, unknown>);
    return { id: "rreq_test", created: true };
  },
  async recordPrivateRequest(payload) {
    parseRoutingRequestReport(payload);
    testState.privatePayloads.push(payload as Record<string, unknown>);
    return null;
  },
  async recordGatewayDecision() {
    throw new Error("unused");
  },
  async eligibleTitle(requestId, trigger) {
    testState.titleEligibilityRequests.push({ requestId, trigger });
    return testState.titleEligibilityResponse.generation;
  },
  async recordTitle(requestId, title) {
    testState.titleUpdates.push({ requestId, title });
    if (testState.titleUpdateStatus !== 200) throw new Error("title update unavailable");
    return true;
  },
};

// The control plane's subscription answers, as the cases set them in `testState`.
const fixtureSubscriptions: HostedSubscriptions = {
  async markUnavailable(hold) {
    const payload: Record<string, unknown> = {
      user_id: hold.userId,
      oauth_provider: hold.provider,
      ...(hold.credentialId === undefined ? {} : { credential_id: hold.credentialId }),
      ...(hold.linkGrantId === undefined ? {} : { link_grant_id: hold.linkGrantId }),
      ...(hold.model === undefined ? {} : { model: hold.model }),
      unavailable_until: hold.until.toISOString(),
      reason: hold.reason,
    };
    testState.subscriptionUnavailableCalls.push(payload);
    return testState.subscriptionHold(payload).next_available;
  },
  async next(request) {
    const body = testState.nextSubscription({
      user_id: request.userId,
      oauth_provider: request.provider,
      model: request.model,
      ...(request.linkGrantId === undefined ? {} : { link_grant_id: request.linkGrantId }),
    });
    return typeof body.credential_id === "string" && typeof body.api_key === "string"
      ? { credentialId: body.credential_id, apiKey: body.api_key }
      : undefined;
  },
  async recordUsage(report) {
    testState.subscriptionUsageCalls.push({
      user_id: report.userId,
      credential_id: report.credentialId,
      utilization: report.usage.utilization,
      resets_at: report.usage.resetsAt.toISOString(),
      windows: report.usage.windows.map((window) => ({
        ...(window.modelFamily === undefined ? {} : { model_family: window.modelFamily }),
        minutes: window.minutes,
        utilization: window.utilization,
        resets_at: window.resetsAt.toISOString(),
      })),
    });
  },
};
const fixturePlatform = createHostedPlatform(fixtureSubscriptions);

const sessionPins = new Map<string, SessionPin>();

// The hosted platform with resolve answered by the fetch mock, and its
// Postgres-backed prefix state and session pins held in memory (resolve and
// that store have their own database tests).
const testPlatform: GatewayPlatform = {
  ...fixturePlatform,
  resolveRouter: hostedResolveRouter(resolveOverFetch),
  ...hostedReporting(testIngest),
  writePrefixState: async (write) => {
    if (testState.prefixStateDelayMs > 0) await sleep(testState.prefixStateDelayMs);
    testState.prefixStatePayloads.push(structuredClone(write) as Record<string, unknown>);
  },
  writePendingLease: async () => {},
  readSessionPin: async ({ routerId, pinKey }) => sessionPins.get(`${routerId}:${pinKey}`) ?? null,
  writeSessionPin: async ({ routerId, pinKey, ...pin }) => {
    sessionPins.set(`${routerId}:${pinKey}`, pin);
  },
};

type AutoRouterAuthorize = Parameters<typeof createRequestHandler>[2] & {};
const noAutoRouterAuthorize: AutoRouterAuthorize = async () => {
  throw new Error("Auto Router authorization was not mocked.");
};
let autoRouterAuthorize: AutoRouterAuthorize = noAutoRouterAuthorize;

/** What the Auto Router's key lookup answers in the next requests. */
export function mockAutoRouterAuthorizer(authorize: AutoRouterAuthorize = noAutoRouterAuthorize): void {
  autoRouterAuthorize = authorize;
}

export function handleRequest(request: Request): Promise<Response> {
  return createRequestHandler(selectorBackendForTest(), testPlatform, (apiKey) => autoRouterAuthorize(apiKey))(request);
}

export function startServer(listenPort: number) {
  return startServerWithBackend(listenPort, selectorBackendForTest(), testPlatform);
}

export function interactionMessageText(
  request: InteractionRequest,
  index: number,
): string {
  const message = request.items.filter((item) => item.type === "message")[index];
  if (!message) throw new Error(`Expected interaction message at index ${index}.`);
  return message.content
    .filter((part) => part.type === "text")
    .map((part) => part.text)
    .join("");
}

// Tests stand in for the production chain with one LLM selector unless a
// case installs its own backend.
function selectorBackendForTest(): SelectorBackend {
  if (testState.dariBackend) return testState.dariBackend;
  const backend = process.env.DARI_ROUTING_SELECTOR_API_KEY
    ? createLlmSelectorBackend({
        model: "openai/gpt-5.6-luna",
        apiKey: process.env.DARI_ROUTING_SELECTOR_API_KEY,
      })
    : missingLlmSelectorBackend();
  return testState.selectorNegotiatesLeases
    ? { ...backend, negotiatedLeaseTurns: async () => SELECTOR_LEASE_TURNS }
    : backend;
}

function missingLlmSelectorBackend(): SelectorBackend {
  return {
    selectorModel: "unconfigured-llm-selector",
    contextWindowChars: async () => {
      throw new HttpError(500, "LLM selector API key is not configured.", "configuration_error");
    },
    select: async () => {
      throw new Error("LLM selector API key is not configured.");
    },
  };
}

export function routerFetchMock(args: {
  expectedRouterId?: string;
  resolveBodyCheck?: (body: Record<string, unknown>) => void;
  resolveResponse:
    | Record<string, unknown>
    | ((body: Record<string, unknown>) => Record<string, unknown>);
}): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "https://api.typesafe.ai/v1/systemone") {
      const body = JSON.parse(String(init?.body)) as { questions: Record<string, unknown> };
      testState.jevRequests.push(body);
      return Response.json(
        testState.jevResponse?.(body) ?? { detail: "no Jev response configured" },
        { status: testState.jevResponse ? 200 : 500 },
      );
    }
    expect(url).toBe(
      `${TEST_RESOLVE_ORIGIN}/routers/${args.expectedRouterId ?? "rtr_managed"}/resolve`,
    );
    expect(init?.method).toBe("POST");
    const resolveBody = JSON.parse(String(init?.body));
    args.resolveBodyCheck?.(resolveBody);
    const resolveResponse = typeof args.resolveResponse === "function"
      ? args.resolveResponse(resolveBody)
      : args.resolveResponse;
    const enabledModels = resolveResponse.enabled_models;
    const providedConfigs = resolveResponse.model_configs;
    const model_configs = Array.isArray(enabledModels)
      ? Object.fromEntries(
          enabledModels.map((model: string) => {
            const existing = (providedConfigs as Record<string, unknown> | undefined)?.[model];
            return [model, existing ?? synthesizedModelConfig(model)];
          }),
        )
      : providedConfigs;
    return Response.json({
      router_id: args.expectedRouterId ?? "rtr_managed",
      api_key_id: null,
      attributed_user_id: null,
      ...resolveResponse,
      model_configs,
    });
  }) as unknown as typeof fetch;
}

// The router envelope every resolve response shares; tests spread this and
// override only the field under test.
/** Models served by Dari's managed key, as resolve sends them (per model, billed as managed). */
export function managedCredentials(keys: Record<string, string>): Record<string, { apiKey: string; managed: true }> {
  return Object.fromEntries(Object.entries(keys).map(([model, apiKey]) => [model, { apiKey, managed: true as const }]));
}

export const routerBase = {
  router_id: "rtr_managed",
  organization_id: "org_1",
  api_key_id: "oak_1",
  attributed_user_id: "usr_attributed",
  enabled_models: ["openai/gpt-4.1-mini"],
  // A saved OpenAI key for other models; the default model on Dari's managed key.
  provider_keys: { openai: "sk-managed-openai" },
  provider_key_sources: { openai: "user" },
  provider_credentials: managedCredentials({ "openai/gpt-4.1-mini": "sk-managed-openai" }),
};

export const DEFAULT_SELECTOR_MODEL = "openai/gpt-5.6-luna";
const TEST_AVERAGE_OUTPUT_TOKENS = {
  off: 1200,
  minimal: 1400,
  low: 1800,
  medium: 2500,
  high: 4000,
  xhigh: 6500,
  max: 10_000,
} as const;

export function testModelConfig(
  model: string,
  cost: {
    input: number;
    output: number;
    cached_input?: number;
    cache_write?: number;
  },
  supportedThinkingLevels: ReadonlyArray<keyof typeof TEST_AVERAGE_OUTPUT_TOKENS> = [
    "off",
    "low",
    "medium",
    "high",
  ],
  overrides: { provider?: string; api?: string } = {},
) {
  const provider = overrides.provider ?? inferredTestProvider(model);
  return {
    provider,
    native_model_id: model.slice(model.indexOf("/") + 1),
    api: overrides.api ?? (provider === "anthropic" ? "anthropic-messages" : "openai-completions"),
    base_url: `https://${provider}.example.test`,
    context_window: 128_000,
    supported_thinking_levels: supportedThinkingLevels,
    average_output_tokens: Object.fromEntries(
      supportedThinkingLevels.map((level) => [level, TEST_AVERAGE_OUTPUT_TOKENS[level]]),
    ),
    cost,
  };
}

function inferredTestProvider(model: string): string {
  // Canonical built-ins served through Fireworks keep an owner namespace id.
  if (
    model === "zai-org/GLM-5.2" ||
    model === "moonshotai/Kimi-K3" ||
    model.startsWith("deepseek-ai/")
  ) {
    return "fireworks";
  }
  return model.slice(0, model.indexOf("/"));
}

function synthesizedModelConfig(model: string) {
  return testModelConfig(model, { input: 0, output: 0 });
}

export function postChat(
  body: Record<string, unknown>,
  headers?: Record<string, string>,
  signal?: AbortSignal,
): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
      signal,
    }),
  );
}

export function postDefaultChat(
  body: Record<string, unknown>,
  headers?: Record<string, string>,
): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/v1/chat/completions", {
      method: "POST",
      headers: {
        Authorization: "Bearer dak_router",
        "Content-Type": "application/json",
        ...headers,
      },
      body: JSON.stringify(body),
    }),
  );
}

export function postResponses(body: Record<string, unknown>, headers?: Record<string, string>): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/v1/responses", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
    }),
  );
}

export function postAnthropic(body: Record<string, unknown>, headers?: Record<string, string>): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/v1/messages", {
      method: "POST",
      headers: {
        "x-api-key": "dak_router",
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
        ...headers,
      },
      body: JSON.stringify(body),
    }),
  );
}

export function postResponsesZstd(body: Record<string, unknown>, headers?: Record<string, string>): Promise<Response> {
  const compressed = Bun.zstdCompressSync(new TextEncoder().encode(JSON.stringify(body)));
  const requestBody = new Uint8Array(compressed.byteLength);
  requestBody.set(compressed);
  return handleRequest(
    new Request("https://routing.test/rtr_managed/v1/responses", {
      method: "POST",
      headers: { Authorization: "Bearer dak_router", "Content-Type": "application/json", "Content-Encoding": "zstd", ...headers },
      body: requestBody,
    }),
  );
}

export function getResponses(headers?: Record<string, string>): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/v1/responses", {
      method: "GET",
      headers: { Authorization: "Bearer dak_router", ...headers },
    }),
  );
}

export function getModels(headers?: Record<string, string>): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/v1/models", {
      method: "GET",
      headers: { Authorization: "Bearer dak_router", ...headers },
    }),
  );
}

export function sseEvents(text: string): Array<{ event: string; data: Record<string, unknown> }> {
  return text
    .trim()
    .split(/\n\n+/)
    .filter(Boolean)
    .map((chunk) => {
      const lines = chunk.split("\n");
      const event = lines.find((line) => line.startsWith("event: "))?.slice("event: ".length) ?? "";
      const dataText = lines.find((line) => line.startsWith("data: "))?.slice("data: ".length) ?? "{}";
      return { event, data: JSON.parse(dataText) };
    });
}

beforeEach(() => {
  mockAutoRouterAuthorizer();
  testState.providerCalls = [];
  testState.selectorRequests = [];
  testState.titleRequests = [];
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{ type: "text", text: JSON.stringify({ selected_model: "openai/gpt-4.1-mini", reasoning_effort: "off", reason: "fast" }) }],
  };
  testState.titleResponse = {
    stopReason: "stop",
    content: [
      { type: "text", text: JSON.stringify({ title: "Inspect Repository Files" }) },
    ],
  };
  testState.selectorDelayMs = 0;
  testState.selectorGate = null;
  testState.streamGapMsByModel = {};
  testState.providerThrowOnceByModel = {};
  testState.providerSoftErrorOnceByModel = new Set();
  testState.providerSoftErrorMessageOnceByModel = {};
  testState.providerSoftErrorCountByModel = {};
  testState.providerHttpErrorOnceByModel = {};
  testState.subscriptionUnavailableCalls = [];
  testState.subscriptionUsageCalls = [];
  testState.nextSubscription = () => ({});
  testState.subscriptionHold = () => ({ updated: true, next_available: false });
  testState.providerUsageOverride = null;
  testState.completionGate = null;
  testState.completionBeforeReturn = null;
  testState.ingestPayloads = [];
  testState.privatePayloads = [];
  testState.prefixStatePayloads = [];
  testState.prefixStateDelayMs = 0;
  sessionPins.clear();
  testState.titleUpdates = [];
  testState.titleEligibilityRequests = [];
  testState.titleEligibilityResponse = { generation: "initial" };
  testState.titleUpdateStatus = 200;
  testState.usageCalls = [];
  testState.streamEvents = null;
  testState.completionResponseOverride = null;
  testState.modelMetadataById = {
    "openai/gpt-4.1-mini": {
      model: {
        id: "gpt-4.1-mini",
        provider: "openai",
        api: "openai-responses",
        reasoning: false,
        input: ["text", "image"],
      },
      supportedThinkingLevels: ["off"],
    },
    "deepseek-ai/DeepSeek-V4-Pro-0813": {
      model: {
        id: "deepseek-ai/DeepSeek-V4-Pro",
        provider: "fireworks",
        api: "openai-completions",
        reasoning: true,
        input: ["text"],
      },
      supportedThinkingLevels: ["off", "minimal", "low", "medium", "high"],
    },
    "anthropic/claude-sonnet-4-6": {
      model: {
        id: "claude-sonnet-4-6",
        provider: "anthropic",
        api: "anthropic-messages",
        reasoning: true,
        input: ["text", "image"],
      },
      supportedThinkingLevels: ["medium", "high"],
    },
  };
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal-token";
  process.env.DARI_ROUTING_SELECTOR_API_KEY = "sk-selector";
  process.env.DARI_CONVERSATION_TITLE_MODEL = "openai/gpt-5.6-luna";
  testState.dariBackend = null;
  testState.selectorNegotiatesLeases = false;
  testState.jevRequests = [];
  testState.jevResponse = null;
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
      expect(Array.isArray(body.prefix_hashes)).toBe(true);
    },
    resolveResponse: {
      ...routerBase,
      evals: [],
    },
  });
});

afterEach(async () => {
  await drainBackgroundTelemetry();
  delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  delete process.env.DARI_ROUTING_SELECTOR_API_KEY;
  globalThis.fetch = originalFetch;
});

afterAll(() => {
  mock.restore();
});

import {
  CHARS_PER_TOKEN,
  RouterCoreError,
  buildSizedSelectorRequest,
  isRecord,
  parseSelectorDecision,
  providerForModel,
  sameRoutingCandidate,
  selectorSafeMessages,
  type CandidateCostEstimate,
  type ChatCompletionRequest,
  type ChatMessage,
  type CustomDefaultTarget,
  type CustomRouterRule,
  type CustomSelectorInput,
  type PreviousDecision,
  type ReasoningEffort,
  type RouterEval,
  type RoutingCandidate,
  type RoutingDecision,
  type SelectorInput,
} from "@dari/router-core";
import { HttpError } from "../http/errors";
import { internalChatCompletionsToInteraction } from "../protocol/input/chat_completions";
import { validateChatCompletionsRequest } from "../protocol/input/chat_completions_validation";
import { internalBackendFetch } from "../platform/internal_backend";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import { requireCandidateModels } from "../models/ids";
import { completeInteractionModel, modelContextWindow } from "../providers/pi";
import type { ClientHarness, ResolvedRouter } from "../types";
import { deriveFallbackDecision } from "./fallback_decision";

export function validateRoutingRequest(request: ChatCompletionRequest, enabledModels: string[]): string[] {
  validateChatCompletionsRequest(request);
  return requireCandidateModels(enabledModels);
}

// The backend enforces the same limit defensively. Fingerprint lookup variants
// are already capped and ordered by their caller; this slice protects other
// internal callers from exceeding the control-plane contract.
export async function resolveRouter(args: {
  routerId: string;
  apiKey?: string;
  organizationId?: string;
  userId?: string;
  prefixHashes?: string[];
  includePublicEvalCatalog?: boolean;
  clientHarness?: ClientHarness;
}): Promise<ResolvedRouter> {
  const identity = args.organizationId
    ? {
        organization_id: args.organizationId,
        ...(args.userId ? { user_id: args.userId } : {}),
      }
    : { api_key: args.apiKey };
  const body = {
    ...identity,
    ...(args.prefixHashes?.length
      ? { prefix_hashes: args.prefixHashes.slice(-ROUTING_PREFIX_HASHES_MAX_COUNT) }
      : {}),
    ...(args.includePublicEvalCatalog ? { include_public_eval_catalog: true } : {}),
    ...(args.clientHarness ? { client_harness: args.clientHarness } : {}),
  };

  let response: Response;
  try {
    response = await internalBackendFetch(`/internal/routing/routers/${encodeURIComponent(args.routerId)}/resolve`, body);
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  if (!response.ok) {
    if (response.status === 401) {
      throw new HttpError(401, "Missing or invalid router/API key.", "routing_key_resolution_failed");
    }
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  let resolved: unknown;
  try {
    resolved = await response.json();
  } catch {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  if (
    !isRecord(resolved) ||
    typeof resolved.router_id !== "string" ||
    resolved.router_id.length === 0 ||
    !("api_key_id" in resolved) ||
    !("attributed_user_id" in resolved) ||
    (resolved.api_key_id !== null && typeof resolved.api_key_id !== "string") ||
    (resolved.attributed_user_id !== null && typeof resolved.attributed_user_id !== "string")
  ) {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  return resolved as ResolvedRouter;
}

export type SelectorTrace = {
  selectorModel: string;
  candidates: RoutingCandidate[];
  selectorInput: SelectorInput | CustomSelectorInput;
  selectorRequest: ChatCompletionRequest;
  outputText: string;
  rejectedOutputTexts?: string[];
  usage: Record<string, unknown> | null;
  latencyMs: number;
};

export type SelectorRun = SelectorTrace & {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
};

export type SelectModelArgs = {
  request: ChatCompletionRequest;
  candidates: RoutingCandidate[];
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
  costEstimates?: CandidateCostEstimate[];
  customRules?: CustomRouterRule[];
  defaultTarget?: CustomDefaultTarget | null;
  sessionId?: string;
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
  imputeEvalScores?: boolean;
};

export type SelectorAdapterArgs = SelectModelArgs & {
  selectorModel: string;
  selectorInput: SelectorInput | CustomSelectorInput;
  selectorRequest: ChatCompletionRequest;
  startedAt: number;
};

export type SelectorAdapter = (args: SelectorAdapterArgs) => Promise<SelectorRun>;

export type SelectorBackend = {
  selectorModel: string;
  contextWindowChars: () => Promise<number>;
  prepareMessages?: (messages: ChatMessage[]) => ChatMessage[];
  select: SelectorAdapter;
  // Turn commitments this backend's deployed policy advertises; empty or
  // absent means per-turn decisions (the runtime then applies its stateless
  // hold). Async because the menu is discovered from the policy endpoint.
  negotiatedLeaseTurns?: () => Promise<readonly number[]>;
};

export type SelectorBackends = {
  llm: SelectorBackend;
  grpoPolicy: SelectorBackend;
};

export function createLlmSelectorBackend(config: {
  model: string;
  apiKey: string;
  reasoningEffort?: ReasoningEffort;
}): SelectorBackend {
  const model = requiredSelectorConfig(config.model, "LLM selector model");
  const apiKey = requiredSelectorConfig(config.apiKey, "LLM selector API key");
  return {
    selectorModel: model,
    contextWindowChars: () => selectorContextWindowChars(model),
    select: (args) => callLlmSelector(args, apiKey, config.reasoningEffort),
  };
}

export const SELECTOR_OUTPUT_ATTEMPTS = 2;

// Exported so the GRPO policy selector can attach the raw policy completion
// to failures the same way the LLM selector does. Without this wrapping,
// selectorTraceFromError() returns null for GRPO failures and the malformed
// completion is never reported to Sentry/telemetry.
export class SelectorOutputError extends HttpError {
  readonly selectorTrace: SelectorTrace;

  constructor(error: HttpError, selectorTrace: SelectorTrace) {
    super(error.status, error.message, error.code, error.param);
    this.selectorTrace = selectorTrace;
  }
}

export function selectorTraceFromError(error: unknown): SelectorTrace | null {
  return error instanceof SelectorOutputError ? error.selectorTrace : null;
}

export async function selectModel(
  args: SelectModelArgs & { selectorBackend: SelectorBackend },
): Promise<SelectorRun> {
  const { selectorBackend } = args;
  const selectorModel = selectorBackend.selectorModel;
  const startedAt = Date.now();
  const contextWindowChars = await selectorBackend.contextWindowChars();
  const safeMessages = selectorSafeMessages(args.request.messages ?? []);
  const { selectorInput, selectorRequest } = buildSizedSelectorRequest({
    candidates: args.candidates,
    evals: args.evals,
    previousDecision: args.previousDecision,
    costEstimates: args.costEstimates,
    customRules: args.customRules,
    defaultTarget: args.defaultTarget,
    selectorModel,
    contextWindowChars,
    messages: selectorBackend.prepareMessages?.(safeMessages) ?? safeMessages,
    modelFallbackEnabled: args.modelFallbackEnabled,
    fallbackRequiresDifferentProvider: args.fallbackRequiresDifferentProvider,
    imputeEvalScores: args.imputeEvalScores,
  });
  const runArgs: SelectorAdapterArgs = {
    ...args,
    selectorModel,
    selectorInput,
    selectorRequest,
    startedAt,
  };
  const run = await selectorBackend.select(runArgs);
  return validateSelectorRun(run, args);
}

async function selectorContextWindowChars(selectorModel: string): Promise<number> {
  const contextWindow = await modelContextWindow(selectorModel);
  if (contextWindow === null) {
    throw new HttpError(
      500,
      `No context window is configured for selector model ${selectorModel}.`,
      "configuration_error"
    );
  }
  return contextWindow * CHARS_PER_TOKEN;
}

async function callLlmSelector(
  args: SelectorAdapterArgs,
  selectorApiKey: string,
  reasoningEffort?: ReasoningEffort,
): Promise<SelectorRun> {
  const rejectedOutputTexts: string[] = [];
  const usages: Array<Record<string, unknown> | null> = [];

  for (let attempt = 1; attempt <= SELECTOR_OUTPUT_ATTEMPTS; attempt += 1) {
    let message: Record<string, unknown>;
    try {
      const completion = await completeInteractionModel({
        model: args.selectorModel,
        request: internalChatCompletionsToInteraction(args.selectorRequest),
        apiKey: selectorApiKey,
        sessionId: args.sessionId,
        ...(reasoningEffort ? { selectedReasoningEffort: reasoningEffort } : {}),
      });
      message = completion.message;
    } catch {
      throw selectorExecutionError(args, rejectedOutputTexts, usages);
    }
    if (message.stopReason === "error" || message.stopReason === "aborted") {
      throw selectorExecutionError(args, rejectedOutputTexts, usages);
    }

    const text = assistantText(message);
    usages.push(isRecord(message.usage) ? message.usage : null);
    try {
      // The managed LLM selector never negotiates leases, so drop any
      // lease_turns_remaining a non-strict provider stamps on the output.
      const { leaseTurnsRemaining: _leaseTurnsRemaining, ...decision } =
        parseSelectorDecision(text).decision;
      return {
        decision,
        selectorModel: args.selectorModel,
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        selectorRequest: args.selectorRequest,
        outputText: text,
        ...(rejectedOutputTexts.length > 0
          ? { rejectedOutputTexts: [...rejectedOutputTexts] }
          : {}),
        usage: aggregateSelectorUsage(usages),
        latencyMs: Date.now() - args.startedAt,
      };
    } catch (error) {
      const mapped = selectorOutputHttpError(error);
      if (!mapped || !isMalformedSelectorOutput(mapped)) throw error;
      if (attempt < SELECTOR_OUTPUT_ATTEMPTS) {
        rejectedOutputTexts.push(text);
        continue;
      }
      throw new SelectorOutputError(mapped, {
        selectorModel: args.selectorModel,
        candidates: args.candidates,
        selectorInput: args.selectorInput,
        selectorRequest: args.selectorRequest,
        outputText: text,
        ...(rejectedOutputTexts.length > 0
          ? { rejectedOutputTexts: [...rejectedOutputTexts] }
          : {}),
        usage: aggregateSelectorUsage(usages),
        latencyMs: Date.now() - args.startedAt,
      });
    }
  }

  throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
}

function validateSelectorRun(run: SelectorRun, args: SelectModelArgs): SelectorRun {
  const selected = {
    model: run.decision.selectedModel,
    reasoningEffort: run.decision.reasoningEffort,
  };
  if (!args.candidates.some((candidate) => sameRoutingCandidate(candidate, selected))) {
    throw new SelectorOutputError(
      new HttpError(
        502,
        "Selector returned a model/thinking-level pair outside this router's candidates.",
        "selector_invalid_candidate",
      ),
      run,
    );
  }
  const { fallbackDecision: _selectorFallback, ...primaryRun } = run;
  const fallbackDecision = deriveFallbackDecision({
    candidates: args.candidates,
    selected,
    enabled: args.modelFallbackEnabled,
    requiresDifferentProvider: args.fallbackRequiresDifferentProvider,
  });
  return fallbackDecision
    ? { ...primaryRun, fallbackDecision }
    : primaryRun;
}

function requiredSelectorConfig(value: string, label: string): string {
  const normalized = value.trim();
  if (!normalized) {
    throw new HttpError(500, `${label} is not configured.`, "configuration_error");
  }
  return normalized;
}

export function providerKeyForSelectedModel(args: {
  selectedModel: string;
  credentials: ResolvedRouter;
}): string {
  const provider = providerForModel(args.selectedModel);
  const key = args.credentials.provider_keys[provider]?.trim();
  if (!key) {
    const source = args.credentials.provider_key_sources?.[provider] ?? "user";
    const prefix = source === "managed" ? "Dari-managed" : "stored";
    throw new HttpError(401, `No ${prefix} ${providerLabel(provider)} provider key is configured for this router.`, "missing_provider_key");
  }
  return key;
}

function assistantText(message: Record<string, unknown>): string {
  const content = message.content;
  if (!Array.isArray(content)) return "";
  return content
    .filter(isRecord)
    .filter((item) => item.type === "text" && typeof item.text === "string")
    .map((item) => String(item.text))
    .join("");
}

function selectorOutputHttpError(error: unknown): HttpError | null {
  if (error instanceof HttpError) return error;
  if (!(error instanceof RouterCoreError) || error.kind !== "selector_output") return null;
  return new HttpError(502, error.message, error.code, error.param);
}

function isMalformedSelectorOutput(error: HttpError): boolean {
  return error.code === "selector_invalid_json" || error.code === "selector_invalid_response";
}

function selectorExecutionError(
  args: SelectorAdapterArgs,
  rejectedOutputTexts: string[],
  usages: Array<Record<string, unknown> | null>,
): HttpError {
  const error = new HttpError(502, "Selector request failed.", "selector_execution_failed");
  const lastOutput = rejectedOutputTexts.at(-1);
  if (lastOutput === undefined) return error;
  return new SelectorOutputError(error, {
    selectorModel: args.selectorModel,
    candidates: args.candidates,
    selectorInput: args.selectorInput,
    selectorRequest: args.selectorRequest,
    outputText: lastOutput,
    ...(rejectedOutputTexts.length > 1
      ? { rejectedOutputTexts: rejectedOutputTexts.slice(0, -1) }
      : {}),
    usage: aggregateSelectorUsage(usages),
    latencyMs: Date.now() - args.startedAt,
  });
}

function aggregateSelectorUsage(
  usages: Array<Record<string, unknown> | null>,
): Record<string, unknown> | null {
  const records = usages.filter((usage): usage is Record<string, unknown> => usage !== null);
  if (records.length === 0) return null;
  if (records.length === 1) return records[0];
  const aggregate: Record<string, unknown> = { ...records.at(-1) };
  for (const key of ["input", "cacheRead", "cacheWrite", "output", "totalTokens"]) {
    const total = sumFiniteField(records, key);
    if (total !== null) aggregate[key] = total;
  }
  const costs = records.flatMap((usage) => isRecord(usage.cost) ? [usage.cost] : []);
  if (costs.length > 0) {
    const aggregateCost: Record<string, unknown> = {
      ...(isRecord(aggregate.cost) ? aggregate.cost : {}),
    };
    for (const key of ["input", "cacheRead", "cacheWrite", "output", "total"]) {
      const total = sumFiniteField(costs, key);
      if (total !== null) aggregateCost[key] = total;
    }
    aggregate.cost = aggregateCost;
  }
  return aggregate;
}

function sumFiniteField(
  records: Array<Record<string, unknown>>,
  key: string,
): number | null {
  const values = records.flatMap((record) =>
    typeof record[key] === "number" && Number.isFinite(record[key])
      ? [record[key] as number]
      : [],
  );
  return values.length > 0 ? values.reduce((sum, value) => sum + value, 0) : null;
}

function providerLabel(provider: string): string {
  if (provider === "openai") return "OpenAI";
  if (provider === "anthropic") return "Anthropic";
  if (provider === "fireworks") return "Fireworks";
  return provider
    .split(/[._-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ") || provider;
}

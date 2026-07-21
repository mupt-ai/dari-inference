import {
  CHARS_PER_TOKEN,
  buildSizedSelectorRequest,
  isRecord,
  parseSelectorDecision,
  providerForModel,
  selectorSafeMessages,
  validateSelectorDecisions,
  type CandidateCostEstimate,
  type ChatCompletionRequest,
  type CustomDefaultTarget,
  type CustomRouterRule,
  type CustomSelectorInput,
  type PreviousDecision,
  type RouterEval,
  type RoutingCandidate,
  type RoutingDecision,
  type SelectorInput,
} from "@dari/router-core";
import { HttpError } from "../http/errors";
import { internalChatCompletionsToInteraction } from "../interaction/chat_completions";
import { validateChatCompletionsRequest } from "../interaction/chat_completions_validation";
import { internalBackendFetch } from "../platform/internal_backend";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import { requireCandidateModels } from "../models/ids";
import { completeInteractionModel, modelContextWindow } from "../providers/pi";
import type { ResolvedRouter } from "../types";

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
    !("api_key_id" in resolved) ||
    !("attributed_user_id" in resolved) ||
    (resolved.api_key_id !== null && typeof resolved.api_key_id !== "string") ||
    (resolved.attributed_user_id !== null && typeof resolved.attributed_user_id !== "string")
  ) {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  return resolved as ResolvedRouter;
}

export type SelectorRun = {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
  selectorModel: string;
  candidates: RoutingCandidate[];
  selectorInput: SelectorInput | CustomSelectorInput;
  selectorRequest: ChatCompletionRequest;
  outputText: string;
  usage: Record<string, unknown> | null;
  latencyMs: number;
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
};

export type SelectorAdapterArgs = SelectModelArgs & {
  selectorModel: string;
  selectorInput: SelectorInput | CustomSelectorInput;
  selectorRequest: ChatCompletionRequest;
  startedAt: number;
};

export type SelectorAdapter = (args: SelectorAdapterArgs) => Promise<SelectorRun>;

export async function selectModel(
  args: SelectModelArgs & { selectorAdapter?: SelectorAdapter },
): Promise<SelectorRun> {
  const selectorModel = process.env.DARI_ROUTING_SELECTOR_MODEL ?? "openai/gpt-5.6-luna";
  const startedAt = Date.now();
  const contextWindowChars = await selectorContextWindowChars(selectorModel);
  const { selectorInput, selectorRequest } = buildSizedSelectorRequest({
    candidates: args.candidates,
    evals: args.evals,
    previousDecision: args.previousDecision,
    costEstimates: args.costEstimates,
    customRules: args.customRules,
    defaultTarget: args.defaultTarget,
    selectorModel,
    contextWindowChars,
    messages: selectorSafeMessages(args.request.messages ?? []),
    modelFallbackEnabled: args.modelFallbackEnabled,
    fallbackRequiresDifferentProvider: args.fallbackRequiresDifferentProvider,
  });
  const runArgs: SelectorAdapterArgs = {
    ...args,
    selectorModel,
    selectorInput,
    selectorRequest,
    startedAt,
  };
  const run = args.selectorAdapter
    ? await args.selectorAdapter(runArgs)
    : await callProductionSelector(runArgs);
  validateSelectorDecisions({
    decision: run.decision,
    fallbackDecision: run.fallbackDecision,
    candidates: args.candidates,
    modelFallbackEnabled: args.modelFallbackEnabled,
    fallbackRequiresDifferentProvider: args.fallbackRequiresDifferentProvider,
  });
  return run;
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

async function callProductionSelector(args: SelectorAdapterArgs): Promise<SelectorRun> {
  const selectorApiKey = process.env.DARI_ROUTING_SELECTOR_API_KEY;
  if (!selectorApiKey) {
    throw new HttpError(500, "DARI_ROUTING_SELECTOR_API_KEY is not configured.", "configuration_error");
  }
  let message: Record<string, unknown>;
  try {
    const completion = await completeInteractionModel({
      model: args.selectorModel,
      request: internalChatCompletionsToInteraction(args.selectorRequest),
      apiKey: selectorApiKey,
      sessionId: args.sessionId,
    });
    message = completion.message;
  } catch {
    throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
  }
  if (message.stopReason === "error" || message.stopReason === "aborted") {
    throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
  }

  const text = assistantText(message);
  const parsed = parseSelectorDecision(text);
  return {
    decision: parsed.decision,
    ...(parsed.fallbackDecision ? { fallbackDecision: parsed.fallbackDecision } : {}),
    selectorModel: args.selectorModel,
    candidates: args.candidates,
    selectorInput: args.selectorInput,
    selectorRequest: args.selectorRequest,
    outputText: text,
    usage: isRecord(message.usage) ? message.usage : null,
    latencyMs: Date.now() - args.startedAt,
  };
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

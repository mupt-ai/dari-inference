import { HttpError } from "../http/errors";
import { internalChatCompletionsToInteraction } from "../interaction/chat_completions";
import { validateChatCompletionsRequest } from "../interaction/chat_completions_validation";
import { internalBackendFetch } from "../platform/internal_backend";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import { providerForModel, requireCandidateModels } from "../models/ids";
import { completeInteractionModel } from "../providers/pi";
import type { CustomDefaultTarget } from "./candidate_resolution";
import {
  buildSelectorInput,
  CUSTOM_SELECTOR_SYSTEM_PROMPT,
  SELECTOR_SYSTEM_PROMPT,
  selectorSafeMessages,
  type CustomSelectorInput,
  type SelectorInput,
} from "./selector_prompt";
import { selectorContextWindowChars, trimMessagesFromFront } from "./selector_truncation";
import {
  isReasoningEffort,
  isRecord,
  sameRoutingCandidate,
} from "../types";
import type {
  CandidateCostEstimate,
  ChatCompletionRequest,
  ChatMessage,
  CustomRouterRule,
  PreviousDecision,
  ResolvedRouter,
  RouterEval,
  RoutingCandidate,
  RoutingDecision,
} from "../types";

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
  const { selectorInput, selectorRequest } = await buildSizedSelectorRequest({
    ...args,
    selectorModel,
    messages: selectorSafeMessages(args.request.messages ?? []),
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
  return validateSelectorRun(run, args);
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
  const parsed = parseDecision(text);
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

function validateSelectorRun(run: SelectorRun, args: SelectModelArgs): SelectorRun {
  const selected = {
    model: run.decision.selectedModel,
    reasoningEffort: run.decision.reasoningEffort,
  };
  if (!args.candidates.some((candidate) => sameRoutingCandidate(candidate, selected))) {
    throw new HttpError(
      502,
      "Selector returned a model/thinking-level pair outside this router's candidates.",
      "selector_invalid_candidate",
    );
  }
  const eligibleFallbacks = args.candidates.filter(
    (candidate) =>
      candidate.model !== selected.model &&
      (!args.fallbackRequiresDifferentProvider ||
        providerForModel(candidate.model) !== providerForModel(selected.model)),
  );
  if (args.modelFallbackEnabled) {
    if (!run.fallbackDecision && eligibleFallbacks.length > 0) {
      throw new HttpError(
        502,
        "Selector response missing an eligible fallback model.",
        "selector_invalid_response",
      );
    }
    if (run.fallbackDecision) {
      const fallback = {
        model: run.fallbackDecision.selectedModel,
        reasoningEffort: run.fallbackDecision.reasoningEffort,
      };
      if (!eligibleFallbacks.some((candidate) => sameRoutingCandidate(candidate, fallback))) {
        throw new HttpError(
          502,
          "Selector returned an ineligible fallback model/thinking-level pair.",
          "selector_invalid_candidate",
        );
      }
    }
  }
  return run;
}

async function buildSizedSelectorRequest(args: {
  request: ChatCompletionRequest;
  candidates: RoutingCandidate[];
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
  costEstimates?: CandidateCostEstimate[];
  customRules?: CustomRouterRule[];
  defaultTarget?: CustomDefaultTarget | null;
  selectorModel: string;
  messages: ChatMessage[];
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
}): Promise<{ selectorInput: SelectorInput | CustomSelectorInput; selectorRequest: ChatCompletionRequest }> {
  const contextWindowChars = await selectorContextWindowChars(args.selectorModel);
  let messages = args.messages;
  let built = buildSelectorRequest({ ...args, messages });
  let previousInputChars = Number.POSITIVE_INFINITY;

  while (true) {
    const inputChars = selectorRequestInputChars(built.selectorRequest);
    if (inputChars <= contextWindowChars) return built;
    if (inputChars >= previousInputChars) {
      throw new HttpError(
        500,
        `Selector prompt cannot fit configured context window for ${args.selectorModel}.`,
        "configuration_error"
      );
    }
    previousInputChars = inputChars;
    messages = trimMessagesFromFront(messages, inputChars - contextWindowChars);
    built = buildSelectorRequest({ ...args, messages });
  }
}

function selectorRequestInputChars(request: ChatCompletionRequest): number {
  return JSON.stringify(request.messages ?? []).length;
}

function buildSelectorRequest(args: {
  request: ChatCompletionRequest;
  candidates: RoutingCandidate[];
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
  costEstimates?: CandidateCostEstimate[];
  customRules?: CustomRouterRule[];
  defaultTarget?: CustomDefaultTarget | null;
  selectorModel: string;
  messages: ChatMessage[];
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
}): { selectorInput: SelectorInput | CustomSelectorInput; selectorRequest: ChatCompletionRequest } {
  const isCustom = args.customRules !== undefined;
  const selectorInput = buildSelectorInput({
    candidates: args.candidates,
    evals: args.evals ?? [],
    previousDecision: args.previousDecision ?? null,
    costEstimates: args.costEstimates ?? null,
    messages: args.messages,
    customRules: args.customRules,
    defaultTarget: args.defaultTarget,
    modelFallbackEnabled: args.modelFallbackEnabled,
    fallbackRequiresDifferentProvider:
      args.fallbackRequiresDifferentProvider,
  });
  return {
    selectorInput,
    selectorRequest: {
      model: args.selectorModel,
      messages: [
        { role: "system", content: isCustom ? CUSTOM_SELECTOR_SYSTEM_PROMPT : SELECTOR_SYSTEM_PROMPT },
        {
          role: "user",
          content: JSON.stringify(selectorInput),
        },
      ],
      // The selector is an internal fixed-purpose JSON pick; it must not inherit
      // the client-facing implicit-medium reasoning default. Selector models
      // must support a true off mode.
      reasoning_effort: "off",
      response_format: {
        type: "json_schema",
        json_schema: {
          name: "routing_decision",
          strict: true,
          schema: {
            type: "object",
            additionalProperties: false,
            properties: {
              selected_model: { type: "string" },
              reasoning_effort: {
                type: "string",
                enum: ["off", "minimal", "low", "medium", "high", "xhigh", "max"],
              },
              reason: { type: "string" },
              fallback_model: {
                anyOf: [{ type: "string" }, { type: "null" }],
              },
              fallback_reasoning_effort: {
                anyOf: [
                  {
                    type: "string",
                    enum: ["off", "minimal", "low", "medium", "high", "xhigh", "max"],
                  },
                  { type: "null" },
                ],
              },
              fallback_reason: {
                anyOf: [{ type: "string" }, { type: "null" }],
              },
            },
            required: [
              "selected_model",
              "reasoning_effort",
              "reason",
              "fallback_model",
              "fallback_reasoning_effort",
              "fallback_reason",
            ],
          },
        },
      },
    },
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

function parseDecision(text: string): {
  decision: RoutingDecision;
  fallbackDecision?: RoutingDecision;
} {
  const trimmed = text.trim().replace(/^```json\s*/i, "").replace(/^```\s*/i, "").replace(/```$/i, "").trim();
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    throw new HttpError(502, "Selector returned invalid JSON.", "selector_invalid_json");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new HttpError(502, "Selector returned invalid routing decision.", "selector_invalid_response");
  }
  const record = parsed as Record<string, unknown>;
  if (typeof record.selected_model !== "string" || record.selected_model === "") {
    throw new HttpError(502, "Selector response missing selected_model.", "selector_invalid_response");
  }
  if (!isReasoningEffort(record.reasoning_effort)) {
    throw new HttpError(
      502,
      "Selector response missing a valid reasoning_effort.",
      "selector_invalid_response",
    );
  }
  const reason = typeof record.reason === "string" ? record.reason.trim() : "";
  const decision = {
    selectedModel: record.selected_model,
    reasoningEffort: record.reasoning_effort,
    reason:
      reason ||
      `Selector selected ${record.selected_model}/${record.reasoning_effort}; no reason was provided.`,
  };
  const fallbackModel = record.fallback_model;
  const fallbackEffort = record.fallback_reasoning_effort;
  const fallbackReason = record.fallback_reason;
  // Selectors that decline a fallback often still explain why in
  // fallback_reason; a missing fallback_model alone means "no fallback".
  const noFallback = fallbackModel === null || fallbackModel === undefined;
  if (noFallback) return { decision };
  if (
    typeof fallbackModel !== "string" ||
    !fallbackModel ||
    !isReasoningEffort(fallbackEffort) ||
    (fallbackReason !== undefined &&
      fallbackReason !== null &&
      typeof fallbackReason !== "string")
  ) {
    throw new HttpError(
      502,
      "Selector response contains an incomplete fallback decision.",
      "selector_invalid_response",
    );
  }
  const normalizedFallbackReason = fallbackReason?.trim() ?? "";
  return {
    decision,
    fallbackDecision: {
      selectedModel: fallbackModel,
      reasoningEffort: fallbackEffort,
      reason:
        normalizedFallbackReason ||
        `Selector ranked ${fallbackModel}/${fallbackEffort} as the fallback; no reason was provided.`,
    },
  };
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

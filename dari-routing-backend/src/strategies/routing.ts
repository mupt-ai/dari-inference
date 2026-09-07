import {
  CHARS_PER_TOKEN,
  RouterCoreError,
  buildSizedSelectorRequest,
  isRecord,
  parseSelectorDecision,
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
  type SelectorLeaseHistoryEntry,
} from "@mupt-ai/dari-router/policy-engine";
import { HttpError } from "../http/errors";
import { executionProviderForModel } from "../models/execution_provider";
import { providerLabel } from "../models/provider_defaults";
import { internalChatCompletionsToInteraction } from "../protocol/input/chat_completions";
import { internalBackendFetch } from "../platform/internal_backend";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import { isBedrockApi } from "../providers/model_capabilities";
import { completeInteractionModel, modelContextWindow } from "../providers/pi";
import type {
  AwsSigV4ProviderAuth,
  BillingAdmissionAction,
  BillingAdmissionDenialCode,
  ClientHarness,
  ProviderAuth,
  RoutingAdmission,
  ResolvedRouter,
} from "../types";
import { BILLING_ADMISSION_ACTION_BY_CODE } from "../types";
import { deriveFallbackDecision } from "./fallback_decision";

// The backend enforces the same limit defensively. Fingerprint lookup variants
// are already capped and ordered by their caller; this slice protects other
// internal callers from exceeding the control-plane contract.
export async function resolveRouter(args: {
  routerId: string;
  apiKey: string;
  prefixHashes?: string[];
  conversationId?: string;
  includePublicEvalCatalog?: boolean;
  clientHarness?: ClientHarness;
  admission?: RoutingAdmission;
}): Promise<ResolvedRouter> {
  const body = {
    api_key: args.apiKey,
    ...(args.prefixHashes?.length
      ? { prefix_hashes: args.prefixHashes.slice(-ROUTING_PREFIX_HASHES_MAX_COUNT) }
      : {}),
    ...(args.conversationId ? { conversation_id: args.conversationId } : {}),
    ...(args.includePublicEvalCatalog ? { include_public_eval_catalog: true } : {}),
    ...(args.clientHarness ? { client_harness: args.clientHarness } : {}),
    ...(args.admission
      ? {
          admission: {
            request_id: args.admission.requestId,
            kind: args.admission.kind,
          },
        }
      : {}),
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
    const expected = await expectedResolutionError(response);
    if (expected) throw expected;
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
  const billingPolicyVersion = resolved.billing_policy_version;
  const admittedAt = resolved.admitted_at;
  const hasAdmissionStamp = billingPolicyVersion !== undefined && billingPolicyVersion !== null;
  const hasAdmittedAt = admittedAt !== undefined && admittedAt !== null;
  if (
    hasAdmissionStamp !== hasAdmittedAt ||
    (args.admission !== undefined && !hasAdmissionStamp) ||
    (args.admission === undefined && hasAdmissionStamp) ||
    (hasAdmissionStamp && !isBillingPolicyVersion(billingPolicyVersion)) ||
    (hasAdmittedAt && !isOffsetDateTime(admittedAt))
  ) {
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  return resolved as ResolvedRouter;
}

function isBillingPolicyVersion(value: unknown): boolean {
  return value === "legacy" || value === "savings_v1";
}

function isOffsetDateTime(value: unknown): boolean {
  if (typeof value !== "string" || value.length === 0) return false;
  if (!/(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return false;
  return Number.isFinite(Date.parse(value));
}

async function expectedResolutionError(response: Response): Promise<HttpError | null> {
  if (response.status !== 402 && response.status !== 424) return null;
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    return null;
  }
  if (!isRecord(payload) || !isRecord(payload.detail)) return null;
  const code = payload.detail.code;
  const message = payload.detail.message;
  if (response.status === 402) {
    const action = payload.detail.action;
    const retryAfterSeconds = payload.detail.retry_after_seconds;
    const expected = billingAdmissionForCode(code);
    if (
      expected === null ||
      typeof message !== "string" ||
      !message.trim() ||
      Array.from(message).length > 500 ||
      action !== expected.action ||
      (retryAfterSeconds !== undefined &&
        retryAfterSeconds !== null &&
        (typeof retryAfterSeconds !== "number" ||
          !Number.isInteger(retryAfterSeconds) ||
          retryAfterSeconds < 1 ||
          retryAfterSeconds > 3_600))
    ) {
      return null;
    }
    return new HttpError(402, message, expected.code, undefined, {
      action: expected.action,
      ...(typeof retryAfterSeconds === "number" ? { retryAfterSeconds } : {}),
    });
  }
  if (
    code !== "personal_subscription_unavailable"
    || typeof message !== "string"
    || !message.trim()
  ) {
    return null;
  }
  return new HttpError(424, message, code);
}

function billingAdmissionForCode(
  value: unknown,
): {
  code: BillingAdmissionDenialCode;
  action: BillingAdmissionAction;
} | null {
  if (
    typeof value !== "string" ||
    !Object.prototype.hasOwnProperty.call(BILLING_ADMISSION_ACTION_BY_CODE, value)
  ) {
    return null;
  }
  const code = value as BillingAdmissionDenialCode;
  return { code, action: BILLING_ADMISSION_ACTION_BY_CODE[code] };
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
  // The configured roster before pruning; anonymous-action selectors assign
  // conversation-stable letters over it. Optional: absent, the active set is
  // treated as the roster.
  allCandidates?: RoutingCandidate[];
  messages: ChatMessage[];
  candidates: RoutingCandidate[];
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
  costEstimates?: CandidateCostEstimate[];
  customRules?: CustomRouterRule[];
  defaultTarget?: CustomDefaultTarget | null;
  sessionId?: string;
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
  executionProviderForModel?: (model: string) => string;
  imputeEvalScores?: boolean;
  imputationReferenceEvals?: RouterEval[];
  task?: ChatMessage | null;
  leaseHistory?: SelectorLeaseHistoryEntry[];
  // Absent means ENABLED — deliberate: training and experiment callers
  // predate the flag and must keep lease-context behavior. When false, the
  // selector input carries no task or lease_history keys (byte-identical to
  // the pre-lease-context shape) and no task is derived from messages.
  leaseContextEnabled?: boolean;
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
  const safeMessages = selectorSafeMessages(args.messages);
  const leaseContextEnabled = args.leaseContextEnabled !== false;
  const task = leaseContextEnabled
    ? args.task ?? safeMessages.find((message) => message.role === "user") ?? null
    : undefined;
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
    ...(leaseContextEnabled
      ? { task, leaseHistory: args.leaseHistory ?? [] }
      : {}),
    modelFallbackEnabled: args.modelFallbackEnabled,
    fallbackRequiresDifferentProvider: args.fallbackRequiresDifferentProvider,
    imputeEvalScores: args.imputeEvalScores,
    imputationReferenceEvals: args.imputationReferenceEvals,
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
    providerForModel: args.executionProviderForModel,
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

export function providerAuthForSelectedModel(args: {
  selectedModel: string;
  credentials: ResolvedRouter;
}): ProviderAuth {
  const provider = executionProviderForModel(args.credentials, args.selectedModel);
  const config = args.credentials.model_configs?.[args.selectedModel];
  const structured = args.credentials.provider_auth?.[provider];
  const key = args.credentials.provider_keys[provider]?.trim();
  if (structured !== undefined) {
    if (
      key
      || (provider !== "amazon-bedrock" && !isBedrockApi(config?.api))
      || !isAwsSigV4ProviderAuth(structured)
    ) {
      throw new HttpError(
        500,
        `Invalid ${providerLabel(provider)} provider authentication is configured for this router.`,
        "provider_configuration_error",
      );
    }
    return structured;
  }
  if (key) return { type: "bearer", apiKey: key };
  const source = args.credentials.provider_key_sources?.[provider] ?? "user";
  const prefix = source === "managed" ? "Dari-managed" : "stored";
  throw new HttpError(
    401,
    `No ${prefix} ${providerLabel(provider)} provider credential is configured for this router.`,
    "missing_provider_key",
  );
}

function isAwsSigV4ProviderAuth(
  value: unknown,
): value is AwsSigV4ProviderAuth {
  return (
    isRecord(value)
    && value.type === "aws_sigv4"
    && typeof value.access_key_id === "string"
    && Boolean(value.access_key_id.trim())
    && typeof value.secret_access_key === "string"
    && Boolean(value.secret_access_key.trim())
    && typeof value.region === "string"
    && Boolean(value.region.trim())
    && (
      value.session_token == null
      || (
        typeof value.session_token === "string"
        && Boolean(value.session_token.trim())
      )
    )
  );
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

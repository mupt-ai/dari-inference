import { codePointLength } from "./text";

/**
 * The control plane's ingest contracts (`RoutingRequestIngestPayload`,
 * `RecordRoutingUsagePayload` in contracts/routing_api.py), checked the way
 * its Pydantic models check them: unknown keys, wrong types, out-of-range
 * values, and incoherent combinations are refused with a ReportError.
 * Decimals stay strings so no amount passes through a float on its way to a
 * `numeric` column.
 */
export class ReportError extends Error {}

type Json = Record<string, unknown>;

export type UsageReport = {
  inputTokens: number | null;
  cacheReadTokens: number | null;
  cacheWriteTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
  inputCostUsd: string | null;
  cacheReadCostUsd: string | null;
  cacheWriteCostUsd: string | null;
  outputCostUsd: string | null;
  totalCostUsd: string | null;
  pricingKnown: boolean;
};

/** A candidate the selector saw: a bare model id, or a model and thinking level. */
export type SelectorCandidate = string | { model: string; thinking_level: string };

export type SelectorReport = {
  selectorModel: string;
  candidateModels: SelectorCandidate[];
  evals: Array<{ id: string; name: string }>;
  costEstimates: Json[] | null;
  previousModel: string | null;
  reason: string | null;
  promptJson: string | null;
  outputText: string | null;
  usage: UsageReport | null;
};

export type BillingAttempt = {
  provider: string;
  model: string;
  provider_key_source: string;
  role: "primary" | "fallback";
  attempt: number;
  outcome: string;
  provider_request_id: string | null;
  provider_input_tokens: number | null;
  provider_cache_read_tokens: number | null;
  provider_cache_write_tokens: number | null;
  provider_output_tokens: number | null;
  provider_input_cost_usd: string | null;
  provider_cache_read_cost_usd: string | null;
  provider_cache_write_cost_usd: string | null;
  provider_output_cost_usd: string | null;
  provider_cost_usd: string | null;
  provider_pricing_known: boolean;
  usage_estimated: boolean;
};

export type PrefixEntryReport = {
  prefixHash: string;
  loosePrefixHash: string | null;
  conversationId: string;
  model: string;
  provider: string | null;
  nextModel: string | null;
  nextReasoningEffort: string | null;
  messageDepth: number;
  leaseDepth: number;
  providerBlockDepth: number | null;
  promptAnchorDepth: number | null;
  inputTokens: number;
  cacheReadTokens: number;
  cacheWriteTokens: number;
  promptTokens: number;
  benchmarkReplayDepth: number | null;
  toolChoiceFp: string;
  responseFormatFp: string;
  reasoningBucket: string | null;
  leaseTurnsRemaining: number | null;
  pendingLeaseModel: string | null;
  pendingLeaseReasoningEffort: string | null;
  pendingLeaseTurns: number | null;
  pendingLeaseReason: string | null;
  pendingLeaseOutputText: string | null;
  reason: string | null;
};

export type ToolSkillEventReport = {
  eventType: string;
  toolCallId: string | null;
  exchangeContextHash: string | null;
  capabilityId: string;
  observedName: string;
  skillVersion: string | null;
  evidenceSource: string;
  ordinal: number;
};

export type ToolResultObservationReport = {
  toolCallId: string;
  exchangeContextHash: string | null;
  ordinal: number;
};

export type GitEventReport = {
  kind: string;
  repository: string;
  number: number | null;
  title: string | null;
  branch: string | null;
  commitSha: string | null;
  ordinal: number;
};

export type LinkReport = {
  grantId: string;
  thinking: string | null;
  tags: Record<string, string>;
  costUsd: string | null;
  credentialId: string | null;
};

export type RoutingRequestReport = {
  requestId: string;
  clientRequestId: string | null;
  organizationId: string;
  routerId: string;
  apiKeyId: string | null;
  attributedUserId: string | null;
  sourceProtocol: string | null;
  requestKind: string | null;
  receivedAt: string;
  completedAt: string | null;
  billingTerminalOutcome: string | null;
  billingProviderAttempts: BillingAttempt[] | null;
  stream: boolean;
  zdr: boolean;
  status: string;
  errorCode: string | null;
  errorMessage: string | null;
  conversationId: string | null;
  agentSessionId: string | null;
  prefixMatchDepth: number | null;
  prefixWarmTokens: number | null;
  messageCount: number;
  hasTools: boolean;
  requestMetadata: Json | null;
  selectedModel: string | null;
  selectedProvider: string | null;
  providerKeySource: string | null;
  selectorLatencyMs: number | null;
  providerLatencyMs: number | null;
  totalLatencyMs: number | null;
  clientRequestJson: string | null;
  clientRequestFormat: string | null;
  clientResponseJson: string | null;
  selector: SelectorReport | null;
  decisionDetails: Json | null;
  providerCall: { stopReason: string | null; usage: UsageReport | null } | null;
  benchmarkReplayCostUsd: string | null;
  benchmarkReplayRawCostUsd: string | null;
  benchmarkModelId: string | null;
  benchmarkEstimatorVersion: string | null;
  benchmarkInputRateUsdPerMtok: string | null;
  benchmarkCachedInputRateUsdPerMtok: string | null;
  benchmarkCacheWriteRateUsdPerMtok: string | null;
  benchmarkOutputRateUsdPerMtok: string | null;
  toolSkillEvents: ToolSkillEventReport[];
  toolResultObservations: ToolResultObservationReport[];
  gitEvents: GitEventReport[];
  prefixEntry: PrefixEntryReport | null;
  touchedPrefixHash: string | null;
  link: LinkReport | null;
};

export type UsageCostReport = {
  organizationId: string;
  routerId: string;
  provider: string;
  model: string;
  providerRequestId: string;
  inputTokens: number;
  cachedInputTokens: number;
  outputTokens: number;
  usageEstimated: boolean;
  inputCostUsd: string | null;
  cachedInputCostUsd: string | null;
  outputCostUsd: string | null;
  totalCostUsd: string;
  startedAt: string;
  endedAt: string;
};

const REASONING_EFFORTS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
const SOURCE_PROTOCOLS = ["openai_chat", "openai_responses", "anthropic_messages", "gemini_generate_content"] as const;
const REQUEST_KINDS = ["user_message", "tool_continuation", "other"] as const;
const BLOB_FORMATS = ["chat_projection_v1", "interaction_request_v1"] as const;
const REQUEST_STATUSES = ["completed", "provider_error", "selector_error", "aborted"] as const;
const TERMINAL_OUTCOMES = ["completed", "customer_canceled", "provider_failed", "selection"] as const;
const ATTEMPT_OUTCOMES = ["completed", "provider_failed", "customer_canceled"] as const;
const KEY_SOURCES = ["user", "managed", "subscription"] as const;
const TOOL_SKILL_EVENT_TYPES = ["tool_call", "skill_use", "skill_load"] as const;
const TOOL_SKILL_EVIDENCE_SOURCES = [
  "model_tool_call",
  "skill_content_injection",
  "skill_command_expansion",
  "skill_tool_activation",
  "skill_file_read",
] as const;
const GIT_EVENT_KINDS = ["opened", "referenced", "push", "commit"] as const;
// Every built-in execution provider, as the usage contract lists them.
const USAGE_PROVIDERS = [
  "fireworks",
  "openai",
  "anthropic",
  "meta",
  "openrouter",
  "vercel-ai-gateway",
  "xai",
  "google",
  "opencode-go",
  "vercel-token-pass",
  "dari",
  "amazon-bedrock",
] as const;
const PREFIX_HASH = /^[0-9a-f]{64}$/;
const COMMIT_SHA = /^[0-9a-f]{40}([0-9a-f]{24})?$/;
const DECIMAL = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;
// An ISO 8601 date-time with an explicit offset: naive times are refused.
const AWARE_DATETIME = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/i;

function fail(message: string): never {
  throw new ReportError(message);
}

function record(value: unknown, label: string, keys: readonly string[]): Json {
  if (typeof value !== "object" || value === null || Array.isArray(value)) fail(`${label} must be an object.`);
  for (const key of Object.keys(value)) {
    if (!keys.includes(key)) fail(`${label}.${key} is not permitted.`);
  }
  return value as Json;
}

function absent(value: unknown): boolean {
  return value === undefined || value === null;
}

function str(value: unknown, label: string, opts: { min?: number; max?: number; pattern?: RegExp } = {}): string {
  if (typeof value !== "string") fail(`${label} must be a string.`);
  const length = codePointLength(value);
  if (opts.min !== undefined && length < opts.min) fail(`${label} is too short.`);
  if (opts.max !== undefined && length > opts.max) fail(`${label} is too long.`);
  if (opts.pattern && !opts.pattern.test(value)) fail(`${label} does not match ${opts.pattern}.`);
  return value;
}

function optStr(value: unknown, label: string, opts: { min?: number; max?: number; pattern?: RegExp } = {}): string | null {
  return absent(value) ? null : str(value, label, opts);
}

function int(value: unknown, label: string, opts: { min?: number; max?: number } = {}): number {
  if (typeof value !== "number" || !Number.isInteger(value)) fail(`${label} must be an integer.`);
  if (opts.min !== undefined && value < opts.min) fail(`${label} must be at least ${opts.min}.`);
  if (opts.max !== undefined && value > opts.max) fail(`${label} must be at most ${opts.max}.`);
  return value;
}

function optInt(value: unknown, label: string, opts: { min?: number; max?: number } = {}): number | null {
  return absent(value) ? null : int(value, label, opts);
}

function bool(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") fail(`${label} must be a boolean.`);
  return value;
}

function oneOf<const T extends readonly string[]>(value: unknown, label: string, values: T): T[number] {
  if (typeof value !== "string" || !values.includes(value)) fail(`${label} must be one of ${values.join(", ")}.`);
  return value;
}

function optOneOf<const T extends readonly string[]>(value: unknown, label: string, values: T): T[number] | null {
  return absent(value) ? null : oneOf(value, label, values);
}

/** A Pydantic `Decimal`: a finite JSON number or decimal string, kept as text. */
function optDecimal(value: unknown, label: string, opts: { nonNegative?: boolean } = {}): string | null {
  if (absent(value)) return null;
  let text: string;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) fail(`${label} must be finite.`);
    text = String(value);
  } else if (typeof value === "string" && DECIMAL.test(value.trim())) {
    text = value.trim();
  } else {
    fail(`${label} must be a decimal.`);
  }
  if (opts.nonNegative && Number(text) < 0) fail(`${label} must be non-negative.`);
  return text;
}

/** `NonNegativeDecimalString`: a string only, unpadded, finite and non-negative. */
function optMoneyString(value: unknown, label: string): string | null {
  if (absent(value)) return null;
  if (typeof value !== "string" || !value || value !== value.trim() || !DECIMAL.test(value)) {
    fail(`${label} must be a non-empty decimal string.`);
  }
  if (Number(value) < 0) fail(`${label} must be non-negative.`);
  return value;
}

function awareDatetime(value: unknown, label: string): string {
  if (typeof value !== "string" || !AWARE_DATETIME.test(value) || Number.isNaN(Date.parse(value))) {
    fail(`${label} must be a date-time with a timezone offset.`);
  }
  return value;
}

function optAwareDatetime(value: unknown, label: string): string | null {
  return absent(value) ? null : awareDatetime(value, label);
}

function list(value: unknown, label: string, max: number): unknown[] {
  if (absent(value)) return [];
  if (!Array.isArray(value)) fail(`${label} must be a list.`);
  if (value.length > max) fail(`${label} has more than ${max} items.`);
  return value;
}

function optJsonObject(value: unknown, label: string): Json | null {
  if (absent(value)) return null;
  if (typeof value !== "object" || Array.isArray(value)) fail(`${label} must be an object.`);
  return value as Json;
}

function parseUsage(value: unknown, label: string): UsageReport | null {
  if (absent(value)) return null;
  const v = record(value, label, [
    "input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "total_tokens",
    "input_cost_usd", "cache_read_cost_usd", "cache_write_cost_usd", "output_cost_usd", "total_cost_usd",
    "pricing_known",
  ]);
  return {
    inputTokens: optInt(v.input_tokens, `${label}.input_tokens`),
    cacheReadTokens: optInt(v.cache_read_tokens, `${label}.cache_read_tokens`),
    cacheWriteTokens: optInt(v.cache_write_tokens, `${label}.cache_write_tokens`),
    outputTokens: optInt(v.output_tokens, `${label}.output_tokens`),
    totalTokens: optInt(v.total_tokens, `${label}.total_tokens`),
    inputCostUsd: optDecimal(v.input_cost_usd, `${label}.input_cost_usd`),
    cacheReadCostUsd: optDecimal(v.cache_read_cost_usd, `${label}.cache_read_cost_usd`),
    cacheWriteCostUsd: optDecimal(v.cache_write_cost_usd, `${label}.cache_write_cost_usd`),
    outputCostUsd: optDecimal(v.output_cost_usd, `${label}.output_cost_usd`),
    totalCostUsd: optDecimal(v.total_cost_usd, `${label}.total_cost_usd`),
    pricingKnown: bool(v.pricing_known, `${label}.pricing_known`),
  };
}

function parseSelector(value: unknown): SelectorReport | null {
  if (absent(value)) return null;
  const v = record(value, "selector", [
    "selector_model", "candidate_models", "evals", "cost_estimates", "previous_model",
    "reason", "prompt_json", "output_text", "usage",
  ]);
  if (!Array.isArray(v.candidate_models)) fail("selector.candidate_models must be a list.");
  return {
    selectorModel: str(v.selector_model, "selector.selector_model"),
    // Model-only entries are accepted while older routing revisions drain.
    candidateModels: v.candidate_models.map((candidate, index): SelectorCandidate => {
      const label = `selector.candidate_models[${index}]`;
      if (typeof candidate === "string") return candidate;
      const c = record(candidate, label, ["model", "thinking_level"]);
      return {
        model: str(c.model, `${label}.model`),
        thinking_level: oneOf(c.thinking_level, `${label}.thinking_level`, REASONING_EFFORTS),
      };
    }),
    evals: list(v.evals, "selector.evals", Number.POSITIVE_INFINITY).map((entry, index) => {
      const e = record(entry, `selector.evals[${index}]`, ["id", "name"]);
      return { id: str(e.id, `selector.evals[${index}].id`), name: str(e.name, `selector.evals[${index}].name`) };
    }),
    costEstimates: absent(v.cost_estimates)
      ? null
      : list(v.cost_estimates, "selector.cost_estimates", Number.POSITIVE_INFINITY).map(
          (estimate, index) => optJsonObject(estimate, `selector.cost_estimates[${index}]`) ?? fail(`selector.cost_estimates[${index}] must be an object.`),
        ),
    previousModel: optStr(v.previous_model, "selector.previous_model"),
    reason: optStr(v.reason, "selector.reason"),
    promptJson: optStr(v.prompt_json, "selector.prompt_json"),
    outputText: optStr(v.output_text, "selector.output_text"),
    usage: parseUsage(v.usage, "selector.usage"),
  };
}

function parseBillingAttempt(value: unknown, index: number): BillingAttempt {
  const label = `billing_provider_attempts[${index}]`;
  const v = record(value, label, [
    "provider", "model", "provider_key_source", "role", "attempt", "outcome", "provider_request_id",
    "provider_input_tokens", "provider_cache_read_tokens", "provider_cache_write_tokens", "provider_output_tokens",
    "provider_input_cost_usd", "provider_cache_read_cost_usd", "provider_cache_write_cost_usd",
    "provider_output_cost_usd", "provider_cost_usd", "provider_pricing_known", "usage_estimated",
  ]);
  const attempt: BillingAttempt = {
    provider: str(v.provider, `${label}.provider`, { min: 1, max: 240 }),
    model: str(v.model, `${label}.model`, { min: 1, max: 240 }),
    provider_key_source: oneOf(v.provider_key_source, `${label}.provider_key_source`, KEY_SOURCES),
    role: oneOf(v.role, `${label}.role`, ["primary", "fallback"] as const),
    attempt: int(v.attempt, `${label}.attempt`, { min: 1, max: 20 }),
    outcome: oneOf(v.outcome, `${label}.outcome`, ATTEMPT_OUTCOMES),
    provider_request_id: optStr(v.provider_request_id, `${label}.provider_request_id`, { min: 1, max: 512 }),
    provider_input_tokens: optInt(v.provider_input_tokens, `${label}.provider_input_tokens`, { min: 0 }),
    provider_cache_read_tokens: optInt(v.provider_cache_read_tokens, `${label}.provider_cache_read_tokens`, { min: 0 }),
    provider_cache_write_tokens: optInt(v.provider_cache_write_tokens, `${label}.provider_cache_write_tokens`, { min: 0 }),
    provider_output_tokens: optInt(v.provider_output_tokens, `${label}.provider_output_tokens`, { min: 0 }),
    provider_input_cost_usd: optMoneyString(v.provider_input_cost_usd, `${label}.provider_input_cost_usd`),
    provider_cache_read_cost_usd: optMoneyString(v.provider_cache_read_cost_usd, `${label}.provider_cache_read_cost_usd`),
    provider_cache_write_cost_usd: optMoneyString(v.provider_cache_write_cost_usd, `${label}.provider_cache_write_cost_usd`),
    provider_output_cost_usd: optMoneyString(v.provider_output_cost_usd, `${label}.provider_output_cost_usd`),
    provider_cost_usd: optMoneyString(v.provider_cost_usd, `${label}.provider_cost_usd`),
    provider_pricing_known: bool(v.provider_pricing_known, `${label}.provider_pricing_known`),
    usage_estimated: absent(v.usage_estimated) ? false : bool(v.usage_estimated, `${label}.usage_estimated`),
  };
  const costs = [
    attempt.provider_input_cost_usd,
    attempt.provider_cache_read_cost_usd,
    attempt.provider_cache_write_cost_usd,
    attempt.provider_output_cost_usd,
    attempt.provider_cost_usd,
  ];
  if (
    (attempt.provider_pricing_known && costs.some((cost) => cost === null))
    || (!attempt.provider_pricing_known && costs.some((cost) => cost !== null))
  ) {
    fail("Known provider pricing requires all five costs; unknown pricing requires null costs.");
  }
  return attempt;
}

/** `validate_routing_billing_provider_attempt_sequence`. */
function checkAttemptSequence(attempts: BillingAttempt[], terminalOutcome: string): void {
  if (terminalOutcome === "selection") {
    if (attempts.length > 0) fail("Auto Router selections carry no provider attempts.");
    return;
  }
  const keys = attempts.map((attempt) => `${attempt.role}:${attempt.attempt}`);
  if (new Set(keys).size !== keys.length) fail("Provider attempt role/number pairs must be unique.");
  if (terminalOutcome === "completed" && attempts.length === 0) {
    fail("Completed execution events require a provider attempt.");
  }
  if (attempts.length === 0) return;
  const finalOutcome = attempts[attempts.length - 1]!.outcome;
  const canceledBetweenAttempts = terminalOutcome === "customer_canceled" && finalOutcome === "provider_failed";
  if (finalOutcome !== terminalOutcome && !canceledBetweenAttempts) {
    fail("The final provider attempt must match the terminal outcome.");
  }
  if (attempts.slice(0, -1).some((attempt) => attempt.outcome !== "provider_failed")) {
    fail("Only the final provider attempt may complete or be canceled.");
  }
  let fallbackStarted = false;
  const roleModels = new Map<string, string>();
  const roleCounts: Record<string, number> = { primary: 0, fallback: 0 };
  for (const attempt of attempts) {
    if (attempt.role === "fallback") fallbackStarted = true;
    else if (fallbackStarted) fail("Primary attempts cannot follow fallback attempts.");
    roleCounts[attempt.role]! += 1;
    if (attempt.attempt !== roleCounts[attempt.role]) {
      fail("Provider attempt numbers must be contiguous within each role.");
    }
    if (!roleModels.has(attempt.role)) roleModels.set(attempt.role, attempt.model);
    if (roleModels.get(attempt.role) !== attempt.model) fail("The model must be stable within a role.");
  }
}

function parsePrefixEntry(value: unknown): PrefixEntryReport | null {
  if (absent(value)) return null;
  const v = record(value, "prefix_entry", [
    "prefix_hash", "loose_prefix_hash", "conversation_id", "model", "provider", "next_model",
    "next_reasoning_effort", "message_depth", "lease_depth", "provider_block_depth", "prompt_anchor_depth",
    "input_tokens", "cache_read_tokens", "cache_write_tokens", "prompt_tokens", "benchmark_replay_depth",
    "tool_choice_fp", "response_format_fp", "reasoning_bucket", "lease_turns_remaining", "pending_lease_model",
    "pending_lease_reasoning_effort", "pending_lease_turns", "pending_lease_reason",
    "pending_lease_output_text", "reason",
  ]);
  const l = (key: string) => `prefix_entry.${key}`;
  return {
    prefixHash: str(v.prefix_hash, l("prefix_hash"), { pattern: PREFIX_HASH }),
    loosePrefixHash: optStr(v.loose_prefix_hash, l("loose_prefix_hash"), { pattern: PREFIX_HASH }),
    conversationId: str(v.conversation_id, l("conversation_id")),
    model: str(v.model, l("model")),
    provider: optStr(v.provider, l("provider")),
    nextModel: optStr(v.next_model, l("next_model")),
    nextReasoningEffort: optOneOf(v.next_reasoning_effort, l("next_reasoning_effort"), REASONING_EFFORTS),
    messageDepth: int(v.message_depth, l("message_depth")),
    leaseDepth: int(v.lease_depth, l("lease_depth")),
    providerBlockDepth: optInt(v.provider_block_depth, l("provider_block_depth")),
    promptAnchorDepth: optInt(v.prompt_anchor_depth, l("prompt_anchor_depth")),
    inputTokens: int(v.input_tokens, l("input_tokens")),
    cacheReadTokens: int(v.cache_read_tokens, l("cache_read_tokens")),
    cacheWriteTokens: int(v.cache_write_tokens, l("cache_write_tokens")),
    promptTokens: int(v.prompt_tokens, l("prompt_tokens")),
    benchmarkReplayDepth: optInt(v.benchmark_replay_depth, l("benchmark_replay_depth")),
    toolChoiceFp: str(v.tool_choice_fp, l("tool_choice_fp")),
    responseFormatFp: str(v.response_format_fp, l("response_format_fp")),
    reasoningBucket: optStr(v.reasoning_bucket, l("reasoning_bucket")),
    leaseTurnsRemaining: optInt(v.lease_turns_remaining, l("lease_turns_remaining")),
    pendingLeaseModel: optStr(v.pending_lease_model, l("pending_lease_model")),
    pendingLeaseReasoningEffort: optOneOf(v.pending_lease_reasoning_effort, l("pending_lease_reasoning_effort"), REASONING_EFFORTS),
    pendingLeaseTurns: optInt(v.pending_lease_turns, l("pending_lease_turns")),
    pendingLeaseReason: optStr(v.pending_lease_reason, l("pending_lease_reason")),
    pendingLeaseOutputText: optStr(v.pending_lease_output_text, l("pending_lease_output_text")),
    reason: optStr(v.reason, l("reason")),
  };
}

function parseToolSkillEvent(value: unknown, index: number): ToolSkillEventReport {
  const label = `tool_skill_events[${index}]`;
  const v = record(value, label, [
    "event_type", "tool_call_id", "exchange_context_hash", "capability_id", "observed_name",
    "skill_version", "evidence_source", "ordinal",
  ]);
  const event: ToolSkillEventReport = {
    eventType: oneOf(v.event_type, `${label}.event_type`, TOOL_SKILL_EVENT_TYPES),
    toolCallId: optStr(v.tool_call_id, `${label}.tool_call_id`, { min: 1, max: 512 }),
    exchangeContextHash: optStr(v.exchange_context_hash, `${label}.exchange_context_hash`, { pattern: PREFIX_HASH }),
    capabilityId: str(v.capability_id, `${label}.capability_id`, { min: 1, max: 512 }),
    observedName: str(v.observed_name, `${label}.observed_name`, { min: 1, max: 512 }),
    skillVersion: optStr(v.skill_version, `${label}.skill_version`, { max: 256 }),
    evidenceSource: oneOf(v.evidence_source, `${label}.evidence_source`, TOOL_SKILL_EVIDENCE_SOURCES),
    ordinal: int(v.ordinal, `${label}.ordinal`, { min: 0 }),
  };
  if ((event.eventType === "skill_load") !== (event.evidenceSource === "skill_file_read")) {
    fail("skill_load events and skill_file_read evidence must be paired.");
  }
  return event;
}

function parseToolResultObservation(value: unknown, index: number): ToolResultObservationReport {
  const label = `tool_result_observations[${index}]`;
  const v = record(value, label, ["tool_call_id", "exchange_context_hash", "ordinal"]);
  return {
    toolCallId: str(v.tool_call_id, `${label}.tool_call_id`, { min: 1, max: 512 }),
    exchangeContextHash: optStr(v.exchange_context_hash, `${label}.exchange_context_hash`, { pattern: PREFIX_HASH }),
    ordinal: int(v.ordinal, `${label}.ordinal`, { min: 0 }),
  };
}

function parseGitEvent(value: unknown, index: number): GitEventReport {
  const label = `git_events[${index}]`;
  const v = record(value, label, ["kind", "repository", "number", "title", "branch", "commit_sha", "ordinal"]);
  return {
    kind: oneOf(v.kind, `${label}.kind`, GIT_EVENT_KINDS),
    repository: str(v.repository, `${label}.repository`, { min: 3, max: 200 }),
    number: optInt(v.number, `${label}.number`, { min: 1 }),
    title: optStr(v.title, `${label}.title`, { max: 300 }),
    branch: optStr(v.branch, `${label}.branch`, { max: 255 }),
    commitSha: optStr(v.commit_sha, `${label}.commit_sha`, { pattern: COMMIT_SHA }),
    ordinal: int(v.ordinal, `${label}.ordinal`, { min: 0 }),
  };
}

function parseLink(value: unknown): LinkReport | null {
  if (absent(value)) return null;
  const v = record(value, "link", ["grant_id", "thinking", "tags", "cost_usd", "credential_id"]);
  const tags = absent(v.tags) ? {} : optJsonObject(v.tags, "link.tags")!;
  if (Object.keys(tags).length > 32) fail("link.tags has more than 32 entries.");
  for (const [key, tag] of Object.entries(tags)) str(tag, `link.tags.${key}`);
  return {
    grantId: str(v.grant_id, "link.grant_id", { min: 1, max: 200 }),
    thinking: optStr(v.thinking, "link.thinking", { max: 64 }),
    tags: tags as Record<string, string>,
    costUsd: optDecimal(v.cost_usd, "link.cost_usd", { nonNegative: true }),
    credentialId: optStr(v.credential_id, "link.credential_id", { max: 255 }),
  };
}

const REPORT_KEYS = [
  "request_id", "client_request_id", "organization_id", "router_id", "api_key_id", "attributed_user_id",
  "source_protocol", "request_kind", "received_at", "completed_at", "billing_terminal_outcome",
  "billing_provider_attempts", "stream", "zdr", "status", "error_code", "error_message", "conversation_id",
  "agent_session_id", "prefix_match_depth", "prefix_warm_tokens", "message_count", "has_tools",
  // Accepted but never stored while pre-removal routing revisions drain.
  "instructions_present",
  "request_metadata", "selected_model", "selected_provider", "provider_key_source", "selector_latency_ms",
  "provider_latency_ms", "total_latency_ms", "client_request_json", "client_request_format",
  "client_response_json", "selector", "decision_details", "provider_call", "benchmark_replay_cost_usd",
  "benchmark_replay_raw_cost_usd", "benchmark_model_id", "benchmark_estimator_version",
  "benchmark_input_rate_usd_per_mtok", "benchmark_cached_input_rate_usd_per_mtok",
  "benchmark_cache_write_rate_usd_per_mtok", "benchmark_output_rate_usd_per_mtok", "tool_skill_events",
  "tool_result_observations", "git_events", "prefix_entry", "touched_prefix_hash", "link",
] as const;

/** One routing request report, as `RoutingRequestIngestPayload` validates it. */
export function parseRoutingRequestReport(value: unknown): RoutingRequestReport {
  const v = record(value, "report", REPORT_KEYS);
  if (!("api_key_id" in v)) fail("api_key_id is required.");
  if (!("attributed_user_id" in v)) fail("attributed_user_id is required.");
  if (!absent(v.instructions_present)) bool(v.instructions_present, "instructions_present");
  const messageCount = int(v.message_count, "message_count");
  const hasTools = bool(v.has_tools, "has_tools");
  const terminalOutcome = optOneOf(v.billing_terminal_outcome, "billing_terminal_outcome", TERMINAL_OUTCOMES);
  const attempts = absent(v.billing_provider_attempts)
    ? null
    : list(v.billing_provider_attempts, "billing_provider_attempts", 20).map(parseBillingAttempt);
  const providerCall = absent(v.provider_call)
    ? null
    : (() => {
        const call = record(v.provider_call, "provider_call", ["stop_reason", "usage"]);
        return { stopReason: optStr(call.stop_reason, "provider_call.stop_reason"), usage: parseUsage(call.usage, "provider_call.usage") };
      })();
  const report: RoutingRequestReport = {
    requestId: str(v.request_id, "request_id", { min: 1, max: 200 }),
    clientRequestId: optStr(v.client_request_id, "client_request_id", { max: 200 }),
    organizationId: str(v.organization_id, "organization_id"),
    routerId: str(v.router_id, "router_id"),
    apiKeyId: optStr(v.api_key_id, "api_key_id"),
    attributedUserId: optStr(v.attributed_user_id, "attributed_user_id"),
    sourceProtocol: optOneOf(v.source_protocol, "source_protocol", SOURCE_PROTOCOLS),
    requestKind: optOneOf(v.request_kind, "request_kind", REQUEST_KINDS),
    // received_at stamps prefix-entry freshness, so an ambiguous (naive)
    // timestamp would silently skew the cache-warmth window.
    receivedAt: awareDatetime(v.received_at, "received_at"),
    completedAt: optAwareDatetime(v.completed_at, "completed_at"),
    billingTerminalOutcome: terminalOutcome,
    billingProviderAttempts: attempts,
    stream: bool(v.stream, "stream"),
    zdr: bool(v.zdr, "zdr"),
    status: oneOf(v.status, "status", REQUEST_STATUSES),
    errorCode: optStr(v.error_code, "error_code"),
    errorMessage: optStr(v.error_message, "error_message"),
    conversationId: optStr(v.conversation_id, "conversation_id"),
    agentSessionId: optStr(v.agent_session_id, "agent_session_id", { max: 64 }),
    prefixMatchDepth: optInt(v.prefix_match_depth, "prefix_match_depth"),
    prefixWarmTokens: optInt(v.prefix_warm_tokens, "prefix_warm_tokens"),
    messageCount,
    hasTools,
    // Optional telemetry: a malformed value must not discard the served request.
    requestMetadata: sanitizeRequestMetadata(v.request_metadata, messageCount, hasTools),
    selectedModel: optStr(v.selected_model, "selected_model"),
    selectedProvider: optStr(v.selected_provider, "selected_provider"),
    providerKeySource: optOneOf(v.provider_key_source, "provider_key_source", KEY_SOURCES),
    selectorLatencyMs: optInt(v.selector_latency_ms, "selector_latency_ms"),
    providerLatencyMs: optInt(v.provider_latency_ms, "provider_latency_ms"),
    totalLatencyMs: optInt(v.total_latency_ms, "total_latency_ms"),
    clientRequestJson: optStr(v.client_request_json, "client_request_json"),
    clientRequestFormat: optOneOf(v.client_request_format, "client_request_format", BLOB_FORMATS),
    clientResponseJson: optStr(v.client_response_json, "client_response_json"),
    selector: parseSelector(v.selector),
    decisionDetails: optJsonObject(v.decision_details, "decision_details"),
    providerCall,
    benchmarkReplayCostUsd: optDecimal(v.benchmark_replay_cost_usd, "benchmark_replay_cost_usd"),
    benchmarkReplayRawCostUsd: optDecimal(v.benchmark_replay_raw_cost_usd, "benchmark_replay_raw_cost_usd"),
    benchmarkModelId: optStr(v.benchmark_model_id, "benchmark_model_id", { max: 512 }),
    benchmarkEstimatorVersion: optStr(v.benchmark_estimator_version, "benchmark_estimator_version", { max: 64 }),
    benchmarkInputRateUsdPerMtok: optDecimal(v.benchmark_input_rate_usd_per_mtok, "benchmark_input_rate_usd_per_mtok"),
    benchmarkCachedInputRateUsdPerMtok: optDecimal(v.benchmark_cached_input_rate_usd_per_mtok, "benchmark_cached_input_rate_usd_per_mtok"),
    benchmarkCacheWriteRateUsdPerMtok: optDecimal(v.benchmark_cache_write_rate_usd_per_mtok, "benchmark_cache_write_rate_usd_per_mtok"),
    benchmarkOutputRateUsdPerMtok: optDecimal(v.benchmark_output_rate_usd_per_mtok, "benchmark_output_rate_usd_per_mtok"),
    toolSkillEvents: list(v.tool_skill_events, "tool_skill_events", 1000).map(parseToolSkillEvent),
    toolResultObservations: list(v.tool_result_observations, "tool_result_observations", 1000).map(parseToolResultObservation),
    gitEvents: list(v.git_events, "git_events", 50).map(parseGitEvent),
    prefixEntry: parsePrefixEntry(v.prefix_entry),
    touchedPrefixHash: optStr(v.touched_prefix_hash, "touched_prefix_hash", { pattern: PREFIX_HASH }),
    link: parseLink(v.link),
  };

  // A Dari Link request is attributed to its grant's user, with no key.
  if (report.attributedUserId !== null && report.apiKeyId === null && report.link === null) {
    fail("api_key_id is required when attributed_user_id is set.");
  }
  if ((report.clientRequestJson === null) !== (report.clientRequestFormat === null)) {
    fail("client_request_json and client_request_format must be provided together.");
  }
  if ((terminalOutcome === null) !== (attempts === null)) {
    fail("billing_terminal_outcome and billing_provider_attempts must be provided together.");
  }
  if (terminalOutcome !== null && attempts !== null) {
    if (report.completedAt === null) fail("Billed routing reports require completed_at.");
    checkAttemptSequence(attempts, terminalOutcome);
  }
  const ordinals = report.toolSkillEvents.map((event) => event.ordinal);
  if (new Set(ordinals).size !== ordinals.length) fail("tool_skill_events ordinals must be unique per request.");
  const resultOrdinals = report.toolResultObservations.map((observation) => observation.ordinal);
  if (new Set(resultOrdinals).size !== resultOrdinals.length) {
    fail("tool_result_observations ordinals must be unique per request.");
  }
  return report;
}

/** One managed-key routed call to bill, as `RecordRoutingUsagePayload` validates it. */
export function parseUsageCostReport(value: unknown): UsageCostReport {
  const v = record(value, "usage", [
    "organization_id", "router_id", "provider", "model", "provider_request_id", "input_tokens",
    "cached_input_tokens", "output_tokens", "usage_estimated", "input_cost_usd", "cached_input_cost_usd",
    "output_cost_usd", "total_cost_usd", "started_at", "ended_at",
  ]);
  const totalCostUsd = optDecimal(v.total_cost_usd, "total_cost_usd", { nonNegative: true });
  if (totalCostUsd === null) fail("total_cost_usd is required.");
  const report: UsageCostReport = {
    organizationId: str(v.organization_id, "organization_id", { min: 1 }),
    routerId: str(v.router_id, "router_id", { min: 1 }),
    provider: oneOf(v.provider, "provider", USAGE_PROVIDERS),
    model: str(v.model, "model", { min: 1 }),
    providerRequestId: str(v.provider_request_id, "provider_request_id", { min: 1 }),
    inputTokens: int(v.input_tokens, "input_tokens", { min: 0 }),
    cachedInputTokens: absent(v.cached_input_tokens) ? 0 : int(v.cached_input_tokens, "cached_input_tokens", { min: 0 }),
    outputTokens: int(v.output_tokens, "output_tokens", { min: 0 }),
    usageEstimated: absent(v.usage_estimated) ? false : bool(v.usage_estimated, "usage_estimated"),
    inputCostUsd: optDecimal(v.input_cost_usd, "input_cost_usd"),
    cachedInputCostUsd: optDecimal(v.cached_input_cost_usd, "cached_input_cost_usd"),
    outputCostUsd: optDecimal(v.output_cost_usd, "output_cost_usd"),
    totalCostUsd,
    startedAt: awareDatetime(v.started_at, "started_at"),
    endedAt: awareDatetime(v.ended_at, "ended_at"),
  };
  if (Date.parse(report.endedAt) < Date.parse(report.startedAt)) fail("ended_at cannot precede started_at.");
  return report;
}

// ---- request_metadata: the fixed, content-free schema (routing_observability_api.py) ----

const MAX_COUNT = 2_147_483_647;

/**
 * `sanitize_routing_request_metadata`: the metadata as its strict schema
 * dumps it (defaults filled, nulls dropped), or null when anything about it
 * is malformed or disagrees with the report's message and tool counts.
 */
export function sanitizeRequestMetadata(value: unknown, messageCount: number, hasTools: boolean): Json | null {
  if (absent(value)) return null;
  let metadata: Json;
  try {
    metadata = strictMetadata(value);
  } catch (error) {
    if (error instanceof ReportError) return null;
    throw error;
  }
  const items = metadata.item_counts as Record<string, number>;
  const declared = metadata.declared_tool_counts as Record<string, number>;
  if (items.message !== messageCount) return null;
  if ((declared.total! > 0) !== hasTools) return null;
  return metadata;
}

function counts(value: unknown, label: string, keys: readonly string[], defaults: Record<string, number> = {}): Record<string, number> {
  const v = record(value, label, keys);
  return Object.fromEntries(
    keys.map((key) => [
      key,
      v[key] === undefined && key in defaults ? defaults[key]! : int(v[key], `${label}.${key}`, { min: 0, max: MAX_COUNT }),
    ]),
  );
}

function strictOptStr(v: Json, key: string, label: string, max?: number): Json {
  if (v[key] === undefined || v[key] === null) return {};
  return { [key]: str(v[key], `${label}.${key}`, { max }) };
}

function strictOptBool(v: Json, key: string, label: string): Json {
  if (v[key] === undefined || v[key] === null) return {};
  return { [key]: bool(v[key], `${label}.${key}`) };
}

function strictOptOneOf(v: Json, key: string, label: string, values: readonly string[]): Json {
  if (v[key] === undefined || v[key] === null) return {};
  return { [key]: oneOf(v[key], `${label}.${key}`, values) };
}

function strictMetadata(value: unknown): Json {
  const v = record(value, "request_metadata", [
    "schema_version", "agent_context", "item_counts", "message_role_counts", "tool_call_counts",
    "declared_tool_counts", "item_content_modality_counts", "continuation_state_counts",
    "instructions_present", "reasoning_history_present", "prompt_cache_key_present", "user_present", "controls",
    "subscription_account",
  ]);
  if (v.schema_version !== 1) fail("schema_version must be 1.");
  const items = counts(v.item_counts, "item_counts", [
    "total", "message", "reasoning", "tool_call", "tool_result", "hosted_tool_call", "hosted_tool_result",
  ]);
  if (items.total !== items.message! + items.reasoning! + items.tool_call! + items.tool_result! + items.hosted_tool_call! + items.hosted_tool_result!) {
    fail("item count total does not match item-kind counts");
  }
  const roles = counts(v.message_role_counts, "message_role_counts", ["system", "developer", "user", "assistant"]);
  const toolCalls = counts(v.tool_call_counts, "tool_call_counts", ["function", "custom", "hosted"]);
  const declared = counts(v.declared_tool_counts, "declared_tool_counts", ["total", "function", "custom", "hosted"]);
  if (declared.total !== declared.function! + declared.custom! + declared.hosted!) {
    fail("declared tool total does not match tool-kind counts");
  }
  const modalities = counts(v.item_content_modality_counts, "item_content_modality_counts", ["text", "image"]);
  // google_thought_signatures defaults while routing revisions that predate it still report.
  const continuation = counts(
    v.continuation_state_counts,
    "continuation_state_counts",
    ["total", "openai_reasoning", "anthropic_thinking", "anthropic_redacted_thinking", "google_thought_signatures"],
    { google_thought_signatures: 0 },
  );
  if (continuation.total !== continuation.openai_reasoning! + continuation.anthropic_thinking! + continuation.anthropic_redacted_thinking! + continuation.google_thought_signatures!) {
    fail("continuation-state total does not match state-kind counts");
  }
  const instructionsPresent = bool(v.instructions_present, "instructions_present");
  const reasoningHistoryPresent = bool(v.reasoning_history_present, "reasoning_history_present");
  const controlsInput = record(v.controls, "controls", [
    "reasoning_effort", "reasoning_enabled", "response_format", "tool_choice", "parallel_tool_calls",
  ]);
  const controls = {
    ...strictOptOneOf(controlsInput, "reasoning_effort", "controls", REASONING_EFFORTS),
    ...strictOptBool(controlsInput, "reasoning_enabled", "controls"),
    ...strictOptOneOf(controlsInput, "response_format", "controls", ["text", "json_object", "json_schema"]),
    ...strictOptOneOf(controlsInput, "tool_choice", "controls", ["any", "auto", "custom", "function", "hosted", "none", "required"]),
    ...strictOptBool(controlsInput, "parallel_tool_calls", "controls"),
  };
  let agentContext: Json | null = null;
  if (!absent(v.agent_context)) {
    const context = record(v.agent_context, "agent_context", ["requestClass", "agentId", "parentAgentId", "agentType"]);
    agentContext = {
      requestClass: oneOf(context.requestClass, "agent_context.requestClass", [
        "main", "subagent", "workflow", "auxiliary", "compaction", "side_reply", "unknown",
      ]),
      ...strictOptStr(context, "agentId", "agent_context", 200),
      ...strictOptStr(context, "parentAgentId", "agent_context", 200),
      ...strictOptStr(context, "agentType", "agent_context", 200),
    };
  }

  if (roles.system! + roles.developer! + roles.user! + roles.assistant! !== items.message) {
    fail("message role counts do not match message item count");
  }
  if ((roles.system! > 0 || roles.developer! > 0) && !instructionsPresent) {
    fail("system or developer messages require instructions presence");
  }
  if (toolCalls.function! + toolCalls.custom! + toolCalls.hosted! !== items.tool_call! + items.hosted_tool_call!) {
    fail("tool-call kind counts do not match tool-call items");
  }
  if (reasoningHistoryPresent !== items.reasoning! > 0) {
    fail("reasoning-history presence does not match reasoning item count");
  }
  return {
    schema_version: 1,
    ...(agentContext === null ? {} : { agent_context: agentContext }),
    item_counts: items,
    message_role_counts: roles,
    tool_call_counts: toolCalls,
    declared_tool_counts: declared,
    item_content_modality_counts: modalities,
    continuation_state_counts: continuation,
    instructions_present: instructionsPresent,
    reasoning_history_present: reasoningHistoryPresent,
    prompt_cache_key_present: bool(v.prompt_cache_key_present, "prompt_cache_key_present"),
    user_present: bool(v.user_present, "user_present"),
    controls,
    ...strictOptStr(v, "subscription_account", "request_metadata", 320),
  };
}

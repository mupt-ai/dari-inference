import {
  CHARS_PER_TOKEN,
  ROUTER_HISTORY_CHAR_BUDGET,
  SELECTOR_LEASE_TURNS,
  anonymizeSelectorInput,
  assignStableAnonymousActions,
  buildAnonymousPolicyPrompt,
  compactRoutingHistory,
  leaseAnswerInstruction,
  parseAnonymousActionSelection,
  reasoningCacheScope,
  sessionRng,
  type ChatCompletionRequest,
  type JsonObject,
  type RoutingDecision,
} from "@mupt-ai/dari-router/policy-engine";
import { randomInt } from "node:crypto";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import {
  parseGrpoPolicyCompletion,
  type GrpoPolicyCompletion,
} from "./grpo_policy_response";
import {
  IMAGE_OMITTED,
  SELECTOR_IMAGE_PLACEHOLDERS,
  type SelectorImage,
} from "@mupt-ai/dari-gateway/strategies/selector_projection";
import {
  SELECTOR_OUTPUT_ATTEMPTS,
  SelectorOutputError,
  type SelectorAdapterArgs,
  type SelectorBackend,
  type SelectorRun,
  type SelectorTrace,
} from "@mupt-ai/dari-gateway/strategies/routing";

const DEFAULT_MAX_PROMPT_TOKENS = 65_536;
// buildSizedSelectorRequest sizes the generic selector JSON. The GRPO adapter
// then renders that input into its anonymous section format, so reserve a
// little of the same policy window for formatting and chat-template framing.
const POLICY_PROMPT_FORMATTING_RESERVE_CHARS = 4_096;
// Bounds how long a request waits on the policy before the LLM selector
// fallback takes over. Generous enough for decode batching/coalescing, but a
// wedged or cold-starting worker (2026-08-03: ~14 minutes) must not hold
// requests — the fallback exists for exactly that window.
const DEFAULT_TIMEOUT_MS = 60_000;
// How long a failed lease discovery stays cached. Long enough to cover the
// gap between the runtime's pre-selection probe and select's own probe within
// one request; short enough that recovery is picked up on the next request.
const DISCOVERY_FAILURE_CACHE_MS = 1_000;
const UINT32_RANGE = 0x1_0000_0000;

export type GrpoPolicyConfig = {
  endpoint: string;
  bearerToken: string;
  model: string;
  maxPromptTokens?: number;
  timeoutMs?: number;
};

export function createGrpoPolicySelectorBackend(
  input: GrpoPolicyConfig,
): SelectorBackend {
  const endpoint = requiredConfigValue(input.endpoint, "GRPO policy endpoint");
  const bearerToken = requiredConfigValue(input.bearerToken, "GRPO policy bearer token");
  const model = requiredConfigValue(input.model, "GRPO policy model");
  let url: URL;
  try {
    url = new URL(endpoint);
  } catch {
    throw configurationError("GRPO policy endpoint must be a valid URL.");
  }
  if ((url.protocol !== "https:" && url.protocol !== "http:") || url.username || url.password) {
    throw configurationError(
      "GRPO policy endpoint must be an HTTP(S) URL without embedded credentials.",
    );
  }
  const config = {
    endpoint: endpoint.replace(/\/+$/, ""),
    bearerToken,
    model,
    maxPromptTokens: positiveIntegerConfig(
      input.maxPromptTokens,
      DEFAULT_MAX_PROMPT_TOKENS,
      "GRPO policy max prompt tokens",
    ),
    timeoutMs: positiveIntegerConfig(
      input.timeoutMs,
      DEFAULT_TIMEOUT_MS,
      "GRPO policy timeout",
    ),
  };
  // The endpoint advertises whether the deployed policy speaks the lease
  // protocol (/v1/models lease_protocol), the lease menu it was trained on
  // (lease_turns; SELECTOR_LEASE_TURNS when absent), and how many images it
  // accepts. A success is
  // cached for the process lifetime. A failure stays cached briefly so the
  // same request's second probe (the runtime probes before selection, and
  // select probes again for the menu) shares the rejection instead of waiting
  // out a second timeout against a wedged endpoint; later requests re-probe.
  let advertised: Promise<PolicyAdvertisement> | undefined;
  const advertisement = (): Promise<PolicyAdvertisement> => {
    if (advertised === undefined) {
      const probe: Promise<PolicyAdvertisement> = fetchPolicyAdvertisement(config)
        .catch((error) => {
          const clear = setTimeout(() => {
            // Guarded so a late-firing timer can only expire its own failed
            // probe, never a probe cached after it.
            if (advertised === probe) advertised = undefined;
          }, DISCOVERY_FAILURE_CACHE_MS);
          clear.unref?.();
          throw error;
        });
      advertised = probe;
    }
    return advertised;
  };
  const negotiatedLeaseTurns = (): Promise<readonly number[]> =>
    advertisement().then(leaseMenu);
  const maxImages = (): Promise<number> =>
    advertisement().then((entry) => entry.maxImages);
  return {
    selectorModel: "grpo-policy",
    negotiatedLeaseTurns,
    maxImages,
    contextWindowChars: async () =>
      Math.max(
        1,
        config.maxPromptTokens * CHARS_PER_TOKEN - POLICY_PROMPT_FORMATTING_RESERVE_CHARS,
      ),
    prepareMessages: (messages) =>
      compactRoutingHistory(messages, ROUTER_HISTORY_CHAR_BUDGET),
    select: (args) => callGrpoPolicy(args, config, advertisement),
  };
}

type PolicyAdvertisement = {
  leaseProtocol: boolean;
  maxImages: number;
  // The policy was trained on cache-grouped action labels ("A:high", "A:low"
  // for thinking levels that share one prompt cache) and expects them.
  cacheGroupedActions: boolean;
  // The lease menu the policy was trained on and is told in its prompt; null
  // for deployments that predate it (they get SELECTOR_LEASE_TURNS, unstated).
  leaseTurns: number[] | null;
};

function leaseMenu(entry: PolicyAdvertisement): readonly number[] {
  if (!entry.leaseProtocol) return [];
  return entry.leaseTurns ?? SELECTOR_LEASE_TURNS;
}

async function callGrpoPolicy(
  args: SelectorAdapterArgs,
  config: Required<GrpoPolicyConfig>,
  advertisement: () => Promise<PolicyAdvertisement>,
): Promise<SelectorRun> {
  // The trained policy's protocol is built around lease-history context;
  // running it without that context would silently degrade routing quality. Refuse loudly so the misconfiguration is visible instead.
  if (args.leaseContextEnabled === false) {
    throw configurationError(
      "The GRPO policy selector requires lease context. " +
        "Enable lease_context_enabled on this router or use a different selector.",
    );
  }
  if (args.candidates.length === 1) {
    const only = args.candidates[0]!;
    return {
      decision: {
        selectedModel: only.model,
        reasoningEffort: only.reasoningEffort,
        reason: "The router has only one compatible model/thinking-level pair.",
      },
      selectorModel: "grpo-policy",
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest: args.selectorRequest,
      outputText: "",
      usage: { policy_bypassed: "single_candidate" },
      latencyMs: Date.now() - args.startedAt,
    };
  }

  const policy = await advertisement();
  const menu = leaseMenu(policy);
  const leaseTurns = menu.length > 0 ? [...menu] : undefined;
  const slots = assignStableAnonymousActions(
    args.allCandidates ?? args.candidates,
    args.candidates,
    args.sessionId === undefined ? randomUnitInterval : sessionRng(args.sessionId),
    policy.cacheGroupedActions
      ? (model) => reasoningCacheScope(model, args.executionProviderForModel?.(model))
      : undefined,
  );
  const anonymousInput = anonymizeSelectorInput(args.selectorInput as JsonObject, slots);
  const policyPrompt = buildAnonymousPolicyPrompt(anonymousInput, slots);
  const [system, user] = policyPrompt.messages;
  // A policy that advertises its menu learned it from this closing line.
  const messages = policy.leaseTurns === null
    ? policyPrompt.messages
    : [{ ...system, content: `${system.content}\n${leaseAnswerInstruction(policy.leaseTurns)}` }, user];
  const textRequest = policySelectorRequest(
    config.model,
    messages,
    policyPrompt.actions,
    leaseTurns,
  );
  // The trace keeps the text-only request so stored selector prompts stay
  // small; only the wire request carries the image bytes.
  const { selectorRequest, policyRequest } = args.images === undefined
    || args.images.length === 0
    ? { selectorRequest: textRequest, policyRequest: textRequest }
    : withPolicyImages(textRequest, args.images, policy.maxImages);

  const rejectedOutputTexts: string[] = [];
  const usages: Array<Record<string, unknown> | null> = [];
  for (let attempt = 1; attempt <= SELECTOR_OUTPUT_ATTEMPTS; attempt += 1) {
    let sample: GrpoPolicyCompletion;
    let rawText = "";
    try {
      const result = await fetchPolicyResponse(config, policyRequest);
      rawText = safeTruncate(result.rawText);
      sample = parseGrpoPolicyCompletion(result.body, config.model);
    } catch (error) {
      // Network/HTTP errors (selector_execution_failed) and unknown errors
      // propagate directly without retry, matching the LLM selector.
      if (error instanceof HttpError && error.code === "selector_invalid_response") {
        if (attempt < SELECTOR_OUTPUT_ATTEMPTS) {
          rejectedOutputTexts.push(rawText || failureText(error));
          continue;
        }
        logInvalidPolicyResponse(rawText || failureText(error), "malformed policy output");
        throw selectorOutputError(
          invalidPolicyResponse(),
          args,
          selectorRequest,
          rawText || failureText(error),
          rejectedOutputTexts,
          usages,
        );
      }
      // Transport error (selector_execution_failed) or unknown error. If we
      // accumulated context from previous malformed attempts, wrap it so the
      // selector trace and usage are not lost in telemetry/Sentry.
      if (rejectedOutputTexts.length > 0 || usages.length > 0) {
        throw selectorOutputError(
          error instanceof HttpError ? error : invalidPolicyResponse(),
          args,
          selectorRequest,
          rawText || failureText(error),
          rejectedOutputTexts,
          usages,
        );
      }
      throw error;
    }

    // Record per-attempt usage so rejected attempts that passed the envelope
    // parse are not invisible in telemetry, matching callLlmSelector.
    const attemptUsage: Record<string, unknown> = attemptUsageFields(sample);

    let selected: ReturnType<typeof parseAnonymousActionSelection>;
    try {
      selected = parseAnonymousActionSelection(sample.completion, slots, leaseTurns);
    } catch {
      usages.push(attemptUsage);
      if (attempt < SELECTOR_OUTPUT_ATTEMPTS) {
        rejectedOutputTexts.push(sample.completion);
        continue;
      }
      logInvalidPolicyResponse(sample.completion, "unparseable anonymous action");
      throw selectorOutputError(
        invalidPolicyResponse(),
        args,
        selectorRequest,
        sample.completion,
        rejectedOutputTexts,
        usages,
      );
    }
    const selectedCandidate = args.candidates.find(
      (candidate) =>
        candidate.model === selected.candidate.model &&
        candidate.reasoningEffort === selected.candidate.reasoningEffort,
    );
    if (selectedCandidate === undefined) {
      usages.push(attemptUsage);
      if (attempt < SELECTOR_OUTPUT_ATTEMPTS) {
        rejectedOutputTexts.push(sample.completion);
        continue;
      }
      logInvalidPolicyResponse(sample.completion, "action resolved to no candidate");
      throw selectorOutputError(
        invalidPolicyResponse(),
        args,
        selectorRequest,
        sample.completion,
        rejectedOutputTexts,
        usages,
      );
    }
    const rationale = sample.reasoning?.trim() ?? "";
    const decision: RoutingDecision = {
      selectedModel: selectedCandidate.model,
      reasoningEffort: selectedCandidate.reasoningEffort,
      // This is persisted into prefix history. Keep it anonymous so a later
      // policy prompt can reuse the rationale without leaking the candidate.
      reason: rationale || `Policy selected Action ${selected.action}.`,
      ...(selected.turns === undefined
        ? {}
        : { leaseTurnsRemaining: selected.turns - 1 }),
    };
    const selectorModel = `grpo-policy/${sample.model}@${sample.hfAdapterRevision.slice(0, 12)}`;

    // Accumulate the winning attempt's usage into the rejected totals.
    usages.push({
      ...attemptUsage,
      selected_action: selected.action,
      ...(selected.turns === undefined ? {} : { selected_lease_turns: selected.turns }),
    });

    return {
      decision,
      selectorModel,
      candidates: args.candidates,
      selectorInput: args.selectorInput,
      selectorRequest,
      // The literal model output: thinking trace (when serving exposes it)
      // followed by the action JSON, so decision details show why it chose.
      outputText:
        sample.reasoning === undefined
          ? sample.completion
          : `<think>${sample.reasoning}</think>${sample.completion}`,
      ...(rejectedOutputTexts.length > 0
        ? { rejectedOutputTexts: [...rejectedOutputTexts] }
        : {}),
      usage: aggregateGrpoUsage(usages),
      latencyMs: Date.now() - args.startedAt,
    };
  }
  // Unreachable: the loop either returns or throws on every path.
  throw invalidPolicyResponse();
}

function selectorOutputError(
  error: HttpError,
  args: SelectorAdapterArgs,
  selectorRequest: ChatCompletionRequest,
  outputText: string,
  rejectedOutputTexts: string[],
  usages?: Array<Record<string, unknown> | null>,
): SelectorOutputError {
  const trace: SelectorTrace = {
    selectorModel: "grpo-policy",
    candidates: args.candidates,
    selectorInput: args.selectorInput,
    selectorRequest,
    outputText,
    ...(rejectedOutputTexts.length > 0
      ? { rejectedOutputTexts: [...rejectedOutputTexts] }
      : {}),
    usage: usages !== undefined ? aggregateGrpoUsage(usages) : null,
    latencyMs: Date.now() - args.startedAt,
  };
  return new SelectorOutputError(error, trace);
}

function logInvalidPolicyResponse(rawText: string, reason: string): void {
  console.error(
    "GRPO policy returned an invalid response",
    JSON.stringify({ reason, completion: rawText }),
  );
}

function failureText(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

// Extracts the per-attempt usage shape (before selected_action and
// selected_lease_turns are known) so it can be accumulated across retries.
function attemptUsageFields(sample: GrpoPolicyCompletion): Record<string, unknown> {
  return {
    input: sample.promptTokens,
    output: sample.completionTokens,
    policy_model: sample.model,
    policy_revision: sample.hfAdapterRevision,
    completion_token_count: sample.completionTokens,
    thinking_token_count: sample.thinkingTokens,
    inference_latency_ms: sample.inferenceLatencyMs,
  };
}

// Sums numeric fields across every recorded attempt and takes the last
// attempt's metadata (policy_model, policy_revision, selected_action, etc.).
function aggregateGrpoUsage(
  usages: Array<Record<string, unknown> | null>,
): Record<string, unknown> | null {
  const records = usages.filter(
    (usage): usage is Record<string, unknown> => usage !== null,
  );
  if (records.length === 0) return null;
  const aggregate: Record<string, unknown> = { ...records.at(-1) };
  for (const key of [
    "input",
    "output",
    "completion_token_count",
    "thinking_token_count",
    "inference_latency_ms",
  ]) {
    const total = sumFiniteField(records, key);
    if (total !== null) aggregate[key] = total;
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

function safeTruncate(value: string, limit = 4096): string {
  return value.length > limit ? `${value.slice(0, limit)}…` : value;
}

function policySelectorRequest(
  model: string,
  messages: ChatCompletionRequest["messages"],
  actions: string[],
  leaseTurns: number[] | undefined,
): ChatCompletionRequest {
  return {
    model,
    messages,
    temperature: 0,
    response_format: {
      type: "json_schema",
      json_schema: {
        name: "anonymous_routing_action",
        strict: true,
        schema: {
          type: "object",
          additionalProperties: false,
          properties: {
            action: { type: "string", enum: actions },
            ...(leaseTurns === undefined
              ? {}
              : { turns: { type: "integer", enum: leaseTurns } }),
          },
          required: leaseTurns === undefined ? ["action"] : ["action", "turns"],
        },
      },
    },
  };
}

// Attaches the images whose placeholders survived history compaction and
// prompt sizing, in the order they appear in the rendered prompt, up to the
// policy's cap. The chat template labels attached pictures 1..N in that
// order, so the surviving placeholders are relabeled to match and any
// placeholder without a picture reverts to the omitted marker. Returns the
// relabeled text-only request for the trace alongside the wire request.
function withPolicyImages(
  request: ChatCompletionRequest,
  images: SelectorImage[],
  maxImages: number,
): { selectorRequest: ChatCompletionRequest; policyRequest: ChatCompletionRequest } {
  const byIndex = new Map(images.map((image) => [image.index, image]));
  const messages = request.messages ?? [];
  const text = messages
    .filter((message) => message.role === "user" && typeof message.content === "string")
    .map((message) => message.content as string)
    .join("\n");
  const attached: SelectorImage[] = [];
  const labels = new Map<number, string>();
  for (const match of text.matchAll(SELECTOR_IMAGE_PLACEHOLDERS)) {
    const index = Number(match[1]);
    const image = byIndex.get(index);
    if (image === undefined || labels.has(index) || attached.length >= maxImages) continue;
    attached.push(image);
    labels.set(index, `<image ${attached.length}>`);
  }
  const relabel = (content: string): string =>
    content.replace(
      SELECTOR_IMAGE_PLACEHOLDERS,
      (placeholder, index: string) => labels.get(Number(index)) ?? IMAGE_OMITTED,
    );
  const textMessages = messages.map((message) =>
    message.role === "user" && typeof message.content === "string"
      ? { ...message, content: relabel(message.content) }
      : message,
  );
  const selectorRequest = { ...request, messages: textMessages };
  if (attached.length === 0) return { selectorRequest, policyRequest: selectorRequest };
  const policyRequest = {
    ...request,
    messages: textMessages.map((message) =>
      message.role === "user" && typeof message.content === "string"
        ? {
            ...message,
            content: [
              { type: "text", text: message.content },
              ...attached.map((image) => ({
                type: "image_url",
                image_url: { url: image.url },
              })),
            ],
          }
        : message,
    ),
  };
  return { selectorRequest, policyRequest };
}

// Performs the HTTP call only; parsing happens in callGrpoPolicy's retry
// loop so a malformed body can be captured in the selector trace and retried.
// Returns both the parsed JSON body and the raw response text, so a
// JSON-level parse failure still leaves the raw text available for the
// selector trace.
export type PolicyFetchResult = {
  body: unknown;
  rawText: string;
};

async function fetchPolicyResponse(
  config: Required<GrpoPolicyConfig>,
  body: ChatCompletionRequest,
): Promise<PolicyFetchResult> {
  let response: Response;
  try {
    response = await fetch(`${config.endpoint}/chat/completions`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${config.bearerToken}`,
        "content-type": "application/json",
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(config.timeoutMs),
    });
  } catch {
    throw new HttpError(
      502,
      "GRPO policy request failed.",
      "selector_execution_failed",
    );
  }
  if (!response.ok) {
    throw new HttpError(
      502,
      `GRPO policy request returned HTTP ${response.status}.`,
      "selector_execution_failed",
    );
  }
  const rawText = await response.text();
  let parsedBody: unknown;
  try {
    parsedBody = JSON.parse(rawText);
  } catch {
    // A 200 with a body that is not valid JSON is a malformed policy output,
    // not a transport failure. Return undefined body so the retry loop can
    // capture rawText in the trace and retry; the envelope parser will throw
    // selector_invalid_response on the undefined body.
    parsedBody = undefined;
  }
  return { body: parsedBody, rawText };
}

function requiredConfigValue(value: string, label: string): string {
  const normalized = value.trim();
  if (!normalized) throw configurationError(`${label} is required.`);
  return normalized;
}

async function fetchPolicyAdvertisement(
  config: Required<GrpoPolicyConfig>,
): Promise<PolicyAdvertisement> {
  let response: Response;
  try {
    response = await fetch(`${config.endpoint}/models`, {
      headers: { authorization: `Bearer ${config.bearerToken}` },
      signal: AbortSignal.timeout(config.timeoutMs),
    });
  } catch {
    throw new HttpError(
      502,
      "GRPO policy protocol discovery failed.",
      "selector_execution_failed",
    );
  }
  if (!response.ok) {
    throw new HttpError(
      502,
      `GRPO policy protocol discovery returned HTTP ${response.status}.`,
      "selector_execution_failed",
    );
  }
  const body = (await response.json().catch(() => null)) as {
    data?: Array<{
      id?: string;
      lease_protocol?: unknown;
      image_input?: unknown;
      cache_grouped_actions?: unknown;
      lease_turns?: unknown;
    }>;
  } | null;
  const entry = body?.data?.find((model) => model.id === config.model);
  if (entry === undefined) {
    throw new HttpError(
      502,
      `GRPO policy endpoint does not serve ${config.model}.`,
      "selector_execution_failed",
    );
  }
  // Absent means a legacy per-turn deployment; anything but a boolean is a
  // malformed advertisement.
  const leaseProtocol = entry.lease_protocol ?? false;
  if (typeof leaseProtocol !== "boolean") throw invalidPolicyResponse();
  // Absent means bare letters, which every deployment before cache grouping uses.
  const cacheGroupedActions = entry.cache_grouped_actions ?? false;
  if (typeof cacheGroupedActions !== "boolean") throw invalidPolicyResponse();
  return {
    leaseProtocol,
    maxImages: advertisedMaxImages(entry.image_input),
    cacheGroupedActions,
    leaseTurns: advertisedLeaseTurns(entry.lease_turns),
  };
}

// Absent means the deployment predates advertised menus. Present, it is the
// distinct positive lease lengths the policy may choose.
function advertisedLeaseTurns(value: unknown): number[] | null {
  if (value === undefined) return null;
  if (
    !Array.isArray(value)
    || value.length === 0
    || value.some((turns) => !Number.isSafeInteger(turns) || turns <= 0)
    || new Set(value).size !== value.length
  ) {
    throw invalidPolicyResponse();
  }
  return value as number[];
}

// Absent or false means a text-only deployment. A deployment that accepts
// images advertises {"max_images": N}.
function advertisedMaxImages(value: unknown): number {
  if (value === undefined || value === false) return 0;
  if (
    typeof value === "object"
    && value !== null
    && "max_images" in value
    && Number.isSafeInteger(value.max_images)
    && (value.max_images as number) >= 0
  ) {
    return value.max_images as number;
  }
  throw invalidPolicyResponse();
}

function positiveIntegerConfig(
  value: number | undefined,
  defaultValue: number,
  label: string,
): number {
  if (value === undefined) return defaultValue;
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw configurationError(`${label} must be a positive integer.`);
  }
  return value;
}

function configurationError(message: string): HttpError {
  return new HttpError(500, message, "configuration_error");
}

function invalidPolicyResponse(): HttpError {
  return new HttpError(
    502,
    "GRPO policy returned an invalid response.",
    "selector_invalid_response",
  );
}

function randomUnitInterval(): number {
  return randomUint32() / UINT32_RANGE;
}

function randomUint32(): number {
  return randomInt(0, UINT32_RANGE);
}


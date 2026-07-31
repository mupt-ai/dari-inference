import {
  CHARS_PER_TOKEN,
  SELECTOR_LEASE_TURNS,
  anonymizeSelectorInput,
  assignAnonymousActions,
  buildAnonymousPolicyPrompt,
  compactRoutingHistory,
  parseAnonymousActionSelection,
  type ChatCompletionRequest,
  type JsonObject,
  type RoutingDecision,
} from "@dari/router-core";
import { randomInt } from "node:crypto";

import { HttpError } from "../http/errors";
import {
  parseGrpoPolicyCompletion,
  type GrpoPolicyCompletion,
} from "./grpo_policy_response";
import type {
  SelectorAdapterArgs,
  SelectorBackend,
  SelectorRun,
} from "./routing";

const DEFAULT_MAX_PROMPT_TOKENS = 65_536;
const DEFAULT_TIMEOUT_MS = 10 * 60_000;
const ROUTER_HISTORY_CHAR_BUDGET = 16_000;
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
  // The menu itself is the code constant SELECTOR_LEASE_TURNS; the endpoint
  // only advertises whether the deployed policy speaks the lease protocol
  // (/v1/models lease_protocol). Cached for the process lifetime; a failed
  // discovery fails the request loudly and retries on the next one.
  let advertisedProtocol: Promise<boolean> | undefined;
  const negotiatedLeaseTurns = (): Promise<readonly number[]> => {
    advertisedProtocol ??= fetchLeaseProtocol(config).catch((error) => {
      advertisedProtocol = undefined;
      throw error;
    });
    return advertisedProtocol.then((leases) => (leases ? SELECTOR_LEASE_TURNS : []));
  };
  return {
    selectorModel: "grpo-policy",
    negotiatedLeaseTurns,
    contextWindowChars: async () => config.maxPromptTokens * CHARS_PER_TOKEN,
    prepareMessages: (messages) =>
      compactRoutingHistory(messages, ROUTER_HISTORY_CHAR_BUDGET),
    select: (args) => callGrpoPolicy(args, config, negotiatedLeaseTurns),
  };
}

async function callGrpoPolicy(
  args: SelectorAdapterArgs,
  config: Required<GrpoPolicyConfig>,
  negotiatedLeaseTurns: () => Promise<readonly number[]>,
): Promise<SelectorRun> {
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

  const menu = await negotiatedLeaseTurns();
  const leaseTurns = menu.length > 0 ? [...menu] : undefined;
  const slots = assignAnonymousActions(args.candidates, randomUnitInterval);
  const anonymousInput = anonymizeSelectorInput(args.selectorInput as JsonObject, slots);
  const policyPrompt = buildAnonymousPolicyPrompt(anonymousInput, slots);
  const selectorRequest = policySelectorRequest(
    config.model,
    policyPrompt.messages,
    policyPrompt.actions,
    leaseTurns,
  );
  const sample = await requestPolicyCompletion(config, selectorRequest);
  let selected: ReturnType<typeof parseAnonymousActionSelection>;
  try {
    selected = parseAnonymousActionSelection(sample.completion, slots, leaseTurns);
  } catch {
    throw invalidPolicyResponse();
  }
  const selectedCandidate = args.candidates.find(
    (candidate) =>
      candidate.model === selected.candidate.model &&
      candidate.reasoningEffort === selected.candidate.reasoningEffort,
  );
  if (selectedCandidate === undefined) throw invalidPolicyResponse();
  const decision: RoutingDecision = {
    selectedModel: selectedCandidate.model,
    reasoningEffort: selectedCandidate.reasoningEffort,
    reason:
      selected.turns === undefined
        ? `Policy selected ${selectedCandidate.model}/${selectedCandidate.reasoningEffort}.`
        : `Policy leased ${selectedCandidate.model}/${selectedCandidate.reasoningEffort} ` +
          `for ${selected.turns} turns.`,
    ...(selected.turns === undefined
      ? {}
      : { leaseTurnsRemaining: selected.turns - 1 }),
  };
  const selectorModel = `grpo-policy/${sample.model}@${sample.hfAdapterRevision.slice(0, 12)}`;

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
    usage: {
      input: sample.promptTokens,
      output: sample.completionTokens,
      policy_model: sample.model,
      policy_revision: sample.hfAdapterRevision,
      completion_token_count: sample.completionTokens,
      thinking_token_count: sample.thinkingTokens,
      inference_latency_ms: sample.inferenceLatencyMs,
      selected_action: selected.action,
      ...(selected.turns === undefined ? {} : { selected_lease_turns: selected.turns }),
    },
    latencyMs: Date.now() - args.startedAt,
  };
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

async function requestPolicyCompletion(
  config: Required<GrpoPolicyConfig>,
  body: ChatCompletionRequest,
): Promise<GrpoPolicyCompletion> {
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

  try {
    return parseGrpoPolicyCompletion(await response.json(), config.model);
  } catch {
    throw invalidPolicyResponse();
  }
}

function requiredConfigValue(value: string, label: string): string {
  const normalized = value.trim();
  if (!normalized) throw configurationError(`${label} is required.`);
  return normalized;
}

async function fetchLeaseProtocol(
  config: Required<GrpoPolicyConfig>,
): Promise<boolean> {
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
    data?: Array<{ id?: string; lease_protocol?: unknown }>;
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
  const advertised = entry.lease_protocol ?? false;
  if (typeof advertised !== "boolean") throw invalidPolicyResponse();
  return advertised;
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

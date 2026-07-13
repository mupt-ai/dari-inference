import { offRequiresWireNone } from "../models/runtime_overrides";
import {
  effectiveReasoningForModel,
  requestedOrDefaultReasoning,
} from "./reasoning";
import { isRecord } from "../types";
import type { ChatCompletionRequest, ResponseFormat } from "../types";

type PiOptionsSupport = {
  getSupportedThinkingLevels?: (model: Record<string, unknown>) => string[];
};

export function buildOptions(
  request: ChatCompletionRequest,
  apiKey: string,
  selectedModel: string,
  model: Record<string, unknown>,
  pi: PiOptionsSupport,
  sessionId?: string,
  defaultReasoningEffort?: string
): Record<string, unknown> {
  const options: Record<string, unknown> = {
    apiKey,
    maxRetries: 0,
    timeoutMs: 1800_000,
    metadata: {
      ...(request.metadata ?? {}),
      ...(request.user ? { user: request.user } : {}),
    },
    // Feeds OpenAI prompt_cache_key + session-affinity headers inside pi-ai;
    // ignored by providers without session-based caching.
    ...(sessionId ? { sessionId } : {}),
  };
  if (request.temperature !== undefined) options.temperature = request.temperature;
  if (request.top_p !== undefined) options.topP = request.top_p;
  if (request.max_completion_tokens !== undefined || request.max_tokens !== undefined) {
    options.maxTokens = request.max_completion_tokens ?? request.max_tokens;
  }
  if (request.stop !== undefined) options.stop = request.stop;
  if (request.tool_choice !== undefined) options.toolChoice = request.tool_choice;
  const payloadPatches: Array<(payload: Record<string, unknown>) => unknown> = [];
  const requestedResponseFormat = request.response_format;
  if (requestedResponseFormat !== undefined) {
    options.responseFormat = responseFormat(requestedResponseFormat);
    // pi-ai 0.79 keeps responseFormat in options but does not serialize it in
    // simple OpenAI adapters, so patch the provider payload at the boundary.
    payloadPatches.push((payload) => payloadWithResponseFormat(payload, requestedResponseFormat, model));
  }

  const requestedReasoning = effectiveReasoningForModel({
    request,
    selectedModel,
    supportedLevels: supportedThinkingLevels(model, pi),
    defaultReasoningEffort: isReasoningEffort(defaultReasoningEffort)
      ? defaultReasoningEffort
      : undefined,
  });
  if (requestedReasoning !== undefined) {
    options.reasoning = requestedReasoning;
  } else if (
    requestedOrDefaultReasoning({
      request,
      defaultReasoningEffort: isReasoningEffort(defaultReasoningEffort)
        ? defaultReasoningEffort
        : undefined,
    }) === "off" &&
    offRequiresWireNone(selectedModel) &&
    model.api === "openai-completions"
  ) {
    // These models only stop reasoning when the payload carries the
    // provider-literal effort "none"; omitting the field (pi-ai's spelling of
    // Dari's "off") leaves them thinking at the provider default.
    payloadPatches.push((payload) => ({ ...payload, reasoning_effort: "none" }));
  }

  if (payloadPatches.length > 0) {
    options.onPayload = (payload: unknown) => applyPayloadPatches(payload, payloadPatches);
  }
  return options;
}

// Chains payload patches, preserving each patch's "undefined means leave the
// payload unchanged" contract for the combined result.
function applyPayloadPatches(
  payload: unknown,
  patches: Array<(payload: Record<string, unknown>) => unknown>
): unknown {
  if (!isRecord(payload)) return undefined;
  let current = payload;
  let changed = false;
  for (const patch of patches) {
    const next = patch(current);
    if (isRecord(next)) {
      current = next;
      changed = true;
    }
  }
  return changed ? current : undefined;
}

function responseFormat(format: ResponseFormat): Record<string, unknown> {
  if (format.type !== "json_schema") return format;
  return {
    type: "json_schema",
    jsonSchema: format.json_schema,
  };
}

function payloadWithResponseFormat(
  payload: unknown,
  format: ResponseFormat,
  model: Record<string, unknown>
): unknown {
  if (!isRecord(payload)) return undefined;
  const providerFormat = providerResponseFormat(format, model);
  if (providerFormat === null) return undefined;
  if (model.api === "openai-responses" || model.api === "azure-openai-responses") {
    return {
      ...payload,
      text: {
        ...(isRecord(payload.text) ? payload.text : {}),
        format: providerFormat,
      },
    };
  }
  if (model.api === "openai-completions") {
    return { ...payload, response_format: providerFormat };
  }
  return undefined;
}

function providerResponseFormat(
  format: ResponseFormat,
  model: Record<string, unknown>
): Record<string, unknown> | null {
  if (format.type === "text") return null;
  if (format.type === "json_object") return format;
  if (model.api === "openai-responses" || model.api === "azure-openai-responses") {
    return { ...format.json_schema, type: "json_schema" };
  }
  return format;
}

export function supportedThinkingLevels(
  model: Record<string, unknown>,
  pi: PiOptionsSupport
): string[] {
  const explicitLevels = model.supportedThinkingLevels;
  if (Array.isArray(explicitLevels)) {
    return explicitLevels.filter((level) => typeof level === "string");
  }
  const levels = pi.getSupportedThinkingLevels?.(model);
  if (Array.isArray(levels)) {
    return levels.filter((level) => typeof level === "string");
  }
  return ["off"];
}

function isReasoningEffort(value: unknown): value is "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max" {
  return (
    value === "off" ||
    value === "minimal" ||
    value === "low" ||
    value === "medium" ||
    value === "high" ||
    value === "xhigh" ||
    value === "max"
  );
}

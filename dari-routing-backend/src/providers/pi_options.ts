import type { InteractionRequest, InteractionResponseFormat, InteractionToolChoice } from "../interaction/types";
import { toolWireName, toolsByWireName } from "../interaction/tool_identity";
import { offRequiresWireNone } from "../models/runtime_overrides";
import { effectiveReasoningForModel } from "./reasoning";
import { isReasoningEffort, isRecord } from "../types";
import type { ReasoningEffort } from "../types";

type PiOptionsSupport = {
  getSupportedThinkingLevels?: (model: Record<string, unknown>) => string[];
};

const ANTHROPIC_FAST_MODE_BETA = "fast-mode-2026-02-01";

export function buildOptions(
  request: InteractionRequest,
  apiKey: string,
  selectedModel: string,
  model: Record<string, unknown>,
  pi: PiOptionsSupport,
  sessionId?: string,
  selectedReasoningEffort?: ReasoningEffort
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
  if (request.generation.temperature !== undefined) options.temperature = request.generation.temperature;
  if (request.generation.topP !== undefined) options.topP = request.generation.topP;
  if (request.generation.maxOutputTokens !== undefined) options.maxTokens = request.generation.maxOutputTokens;
  if (request.generation.stop !== undefined) options.stop = request.generation.stop;
  const payloadPatches: Array<(payload: Record<string, unknown>) => unknown> = [];
  const requestedToolChoice = request.toolChoice;
  if (requestedToolChoice !== undefined) {
    payloadPatches.push((payload) => payloadWithToolChoice(payload, requestedToolChoice, model));
  }
  if (request.tools.some((tool) => tool.kind === "function" && tool.strict !== undefined)) {
    payloadPatches.push((payload) => payloadWithStrictTools(payload, request, model));
  }
  const requestedResponseFormat = request.responseFormat;
  if (requestedResponseFormat !== undefined) {
    options.responseFormat = responseFormat(requestedResponseFormat);
    // Pi keeps responseFormat in options but does not serialize it in simple
    // OpenAI adapters, so patch the provider payload at the boundary.
    payloadPatches.push((payload) => payloadWithResponseFormat(payload, requestedResponseFormat, model));
  }
  const parallelToolCalls = request.parallelToolCalls;
  if (parallelToolCalls !== undefined) {
    payloadPatches.push((payload) => payloadWithParallelToolCalls(payload, parallelToolCalls, model));
  }
  if (model.fastMode === true) {
    if (model.provider === "openai" && model.api === "openai-responses") {
      // Pi's simple adapter currently drops serviceTier while lowering its
      // options, so patch the provider payload as well. Keep the option for
      // usage-pricing fallback once the adapter preserves it end to end.
      options.serviceTier = "priority";
      payloadPatches.push((payload) => ({ ...payload, service_tier: "priority" }));
    } else if (model.provider === "openai" && model.api === "openai-completions") {
      payloadPatches.push((payload) => ({ ...payload, service_tier: "priority" }));
    } else if (model.provider === "anthropic" && model.api === "anthropic-messages") {
      payloadPatches.push((payload) => ({ ...payload, speed: "fast" }));
      options.headers = { "anthropic-beta": ANTHROPIC_FAST_MODE_BETA };
    }
  }

  const effectiveReasoning = effectiveReasoningForModel({
    request,
    selectedModel,
    supportedLevels: supportedThinkingLevels(model, pi),
    selectedReasoningEffort,
    defaultReasoningEffort: isReasoningEffort(model.defaultThinkingLevel)
      ? model.defaultThinkingLevel
      : undefined,
  });
  if (effectiveReasoning !== undefined && effectiveReasoning !== "off") {
    options.reasoning = effectiveReasoning;
  } else if (
    effectiveReasoning === "off" &&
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

function responseFormat(format: InteractionResponseFormat): Record<string, unknown> {
  if (format.type !== "json_schema") return format;
  const { type: _, ...jsonSchema } = format;
  return {
    type: "json_schema",
    jsonSchema,
  };
}

function payloadWithResponseFormat(
  payload: unknown,
  format: InteractionResponseFormat,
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
  format: InteractionResponseFormat,
  model: Record<string, unknown>
): Record<string, unknown> | null {
  if (format.type === "text") return null;
  if (format.type === "json_object") return format;
  const { type: _, ...jsonSchema } = format;
  if (model.api === "openai-responses" || model.api === "azure-openai-responses") {
    return { ...jsonSchema, type: "json_schema" };
  }
  return { type: "json_schema", json_schema: jsonSchema };
}

function payloadWithToolChoice(
  payload: Record<string, unknown>,
  choice: InteractionToolChoice,
  model: Record<string, unknown>
): Record<string, unknown> {
  if (model.api === "anthropic-messages") {
    const toolChoice = typeof choice === "string"
      ? { type: choice === "required" || choice === "any" ? "any" : choice }
      : { type: "tool", name: toolWireName(choice.namespace, choice.name) };
    return { ...payload, tool_choice: toolChoice };
  }
  if (model.api === "openai-responses" || model.api === "azure-openai-responses") {
    const toolChoice = typeof choice === "string"
      ? choice === "any" ? "required" : choice
      // Pi currently declares both interaction tool kinds as JSON function tools.
      : { type: "function", name: toolWireName(choice.namespace, choice.name) };
    return { ...payload, tool_choice: toolChoice };
  }
  const toolChoice = typeof choice === "string"
    ? choice === "any" ? "required" : choice
    : { type: "function", function: { name: toolWireName(choice.namespace, choice.name) } };
  return { ...payload, tool_choice: toolChoice };
}

function payloadWithStrictTools(
  payload: Record<string, unknown>,
  request: Pick<InteractionRequest, "tools">,
  model: Record<string, unknown>
): unknown {
  if (!Array.isArray(payload.tools)) return undefined;
  if (
    model.api !== "openai-responses" &&
    model.api !== "azure-openai-responses" &&
    model.api !== "openai-completions"
  ) {
    return undefined;
  }
  const definitions = toolsByWireName(request.tools);
  return {
    ...payload,
    tools: payload.tools.map((entry) => {
      if (!isRecord(entry)) return entry;
      const definition = model.api === "openai-completions" && isRecord(entry.function) ? entry.function : entry;
      const tool = typeof definition.name === "string" ? definitions.get(definition.name) : undefined;
      if (!tool || tool.kind !== "function" || tool.strict === undefined) return entry;
      if (model.api === "openai-completions") {
        return { ...entry, function: { ...definition, strict: tool.strict } };
      }
      return { ...entry, strict: tool.strict };
    }),
  };
}

function payloadWithParallelToolCalls(
  payload: Record<string, unknown>,
  enabled: boolean,
  model: Record<string, unknown>
): unknown {
  if (model.api === "openai-responses" || model.api === "azure-openai-responses" || model.api === "openai-completions") {
    return { ...payload, parallel_tool_calls: enabled };
  }
  if (model.api === "anthropic-messages" && !enabled) {
    const current = isRecord(payload.tool_choice) ? payload.tool_choice : {};
    return {
      ...payload,
      tool_choice: {
        type: typeof current.type === "string" ? current.type : "auto",
        ...current,
        disable_parallel_tool_use: true,
      },
    };
  }
  return undefined;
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

import { HttpError } from "./errors";
import { internalBackendFetch } from "./internal_backend";
import { providerForModel, requireCandidateModels } from "./model";
import { completeModel } from "./pi";
import { validateReasoningOptions } from "./reasoning";
import { SELECTOR_MAX_OUTPUT_TOKENS, truncateForContextError } from "./selector_truncation";
import { isRecord } from "./types";
import type {
  CandidateCostEstimate,
  ChatCompletionRequest,
  ChatMessage,
  PreviousDecision,
  ResolvedRouter,
  RouterEval,
  RoutingDecision,
} from "./types";

export function validateRoutingRequest(request: ChatCompletionRequest, enabledModels: string[]): string[] {
  if (request.model !== "dari/routing") {
    throw new HttpError(400, "Only model 'dari/routing' is supported.", "unsupported_model", "model");
  }
  if (!Array.isArray(request.messages) || request.messages.length === 0) {
    throw new HttpError(400, "messages must include at least one message.", "invalid_request_error", "messages");
  }
  validateMessages(request.messages);
  validateRequestOptions(request);
  validateTools(request.tools);
  validateToolChoice(request.tool_choice);
  validateResponseFormat(request.response_format);
  validateReasoningOptions(request);
  return requireCandidateModels(enabledModels);
}

function validateMessages(messages: unknown[]): void {
  messages.forEach((message, messageIndex) => {
    if (!isRecord(message)) {
      throw new HttpError(400, `messages[${messageIndex}] must be an object.`, "invalid_request_error", `messages.${messageIndex}`);
    }
    if (typeof message.role !== "string" || !["system", "developer", "user", "assistant", "tool"].includes(message.role)) {
      throw new HttpError(400, `Unsupported message role at messages[${messageIndex}].role.`, "invalid_request_error", `messages.${messageIndex}.role`);
    }
    validateMessageContent(message.content, messageIndex);
    validateMessageToolCalls(message.tool_calls, messageIndex);
    if (message.role === "tool" && (typeof message.tool_call_id !== "string" || message.tool_call_id.trim() === "")) {
      throw new HttpError(400, `messages[${messageIndex}].tool_call_id is required for tool messages.`, "invalid_request_error", `messages.${messageIndex}.tool_call_id`);
    }
  });
}

function validateMessageContent(content: unknown, messageIndex: number): void {
  if (content === undefined || content === null || typeof content === "string") return;
  if (!Array.isArray(content)) {
    throw new HttpError(400, `messages[${messageIndex}].content must be a string, an array, or null.`, "invalid_request_error", `messages.${messageIndex}.content`);
  }
  content.forEach((part, partIndex) => {
    if (!isRecord(part)) {
      throw new HttpError(400, `Unsupported content part at messages[${messageIndex}].content[${partIndex}].`, "invalid_request_error", `messages.${messageIndex}.content.${partIndex}`);
    }
    if (part.type === "text") {
      if (typeof part.text !== "string") {
        throw new HttpError(400, `messages[${messageIndex}].content[${partIndex}].text must be a string.`, "invalid_request_error", `messages.${messageIndex}.content.${partIndex}.text`);
      }
      return;
    }
    if (part.type === "image_url") {
      const imageUrl = part.image_url;
      const url = isRecord(imageUrl) && typeof imageUrl.url === "string" ? imageUrl.url : "";
      if (!isSupportedDataImageURL(url)) {
        throw new HttpError(400, `Unsupported image_url at messages[${messageIndex}].content[${partIndex}]; use a base64 data URL.`, "invalid_request_error", `messages.${messageIndex}.content.${partIndex}.image_url`);
      }
      return;
    }
    throw new HttpError(400, `Unsupported content part at messages[${messageIndex}].content[${partIndex}].`, "invalid_request_error", `messages.${messageIndex}.content.${partIndex}.type`);
  });
}

function validateMessageToolCalls(toolCalls: unknown, messageIndex: number): void {
  if (toolCalls === undefined) return;
  if (!Array.isArray(toolCalls)) {
    throw new HttpError(400, `messages[${messageIndex}].tool_calls must be an array.`, "invalid_request_error", `messages.${messageIndex}.tool_calls`);
  }
  toolCalls.forEach((toolCall, toolCallIndex) => {
    if (!isRecord(toolCall)) {
      throw new HttpError(400, `messages[${messageIndex}].tool_calls[${toolCallIndex}] must be an object.`, "invalid_request_error", `messages.${messageIndex}.tool_calls.${toolCallIndex}`);
    }
    if (toolCall.type !== undefined && toolCall.type !== "function") {
      throw new HttpError(400, `Unsupported tool call type at messages[${messageIndex}].tool_calls[${toolCallIndex}].type.`, "invalid_request_error", `messages.${messageIndex}.tool_calls.${toolCallIndex}.type`);
    }
    if (typeof toolCall.id !== "string" || toolCall.id.trim() === "") {
      throw new HttpError(400, `messages[${messageIndex}].tool_calls[${toolCallIndex}].id must be a non-empty string.`, "invalid_request_error", `messages.${messageIndex}.tool_calls.${toolCallIndex}.id`);
    }
    const fn = toolCall.function;
    if (!isRecord(fn) || typeof fn.name !== "string" || fn.name.trim() === "") {
      throw new HttpError(400, `messages[${messageIndex}].tool_calls[${toolCallIndex}].function.name must be a non-empty string.`, "invalid_request_error", `messages.${messageIndex}.tool_calls.${toolCallIndex}.function.name`);
    }
    if (fn.arguments !== undefined && typeof fn.arguments !== "string" && !isRecord(fn.arguments)) {
      throw new HttpError(400, `messages[${messageIndex}].tool_calls[${toolCallIndex}].function.arguments must be a JSON string or object.`, "invalid_request_error", `messages.${messageIndex}.tool_calls.${toolCallIndex}.function.arguments`);
    }
  });
}

function validateRequestOptions(request: ChatCompletionRequest): void {
  if (request.stream !== undefined && typeof request.stream !== "boolean") {
    throw new HttpError(400, "stream must be a boolean.", "invalid_request_error", "stream");
  }
  if (request.prompt_cache_key !== undefined && typeof request.prompt_cache_key !== "string") {
    throw new HttpError(400, "prompt_cache_key must be a string.", "invalid_request_error", "prompt_cache_key");
  }
  validateNumberOption(request.temperature, "temperature");
  validateNumberOption(request.top_p, "top_p");
  validateNumberOption(request.max_tokens, "max_tokens");
  validateNumberOption(request.max_completion_tokens, "max_completion_tokens");
  if (request.stop !== undefined && typeof request.stop !== "string" && (!Array.isArray(request.stop) || request.stop.some((item) => typeof item !== "string"))) {
    throw new HttpError(400, "stop must be a string or an array of strings.", "invalid_request_error", "stop");
  }
  if (request.metadata !== undefined && !isRecord(request.metadata)) {
    throw new HttpError(400, "metadata must be an object.", "invalid_request_error", "metadata");
  }
  if (request.user !== undefined && typeof request.user !== "string") {
    throw new HttpError(400, "user must be a string.", "invalid_request_error", "user");
  }
  if (request.routing !== undefined) {
    if (!isRecord(request.routing)) {
      throw new HttpError(400, "routing must be an object.", "invalid_request_error", "routing");
    }
    if (request.routing.instructions !== undefined && typeof request.routing.instructions !== "string") {
      throw new HttpError(400, "routing.instructions must be a string.", "invalid_request_error", "routing.instructions");
    }
  }
  const raw = request as Record<string, unknown>;
  if (raw.n !== undefined && raw.n !== 1) {
    throw new HttpError(400, "Only n=1 is supported.", "invalid_request_error", "n");
  }
}

function validateNumberOption(value: unknown, param: string): void {
  if (value !== undefined && (typeof value !== "number" || !Number.isFinite(value))) {
    throw new HttpError(400, `${param} must be a number.`, "invalid_request_error", param);
  }
}

function validateTools(tools: unknown): void {
  if (tools === undefined) return;
  if (!Array.isArray(tools)) {
    throw new HttpError(400, "tools must be an array.", "invalid_request_error", "tools");
  }
  tools.forEach((tool, index) => {
    if (!isRecord(tool) || tool.type !== "function" || !isRecord(tool.function)) {
      throw new HttpError(400, `tools[${index}] must be an OpenAI function tool.`, "invalid_request_error", `tools.${index}`);
    }
    const fn = tool.function;
    if (typeof fn.name !== "string" || fn.name.trim() === "") {
      throw new HttpError(400, `tools[${index}].function.name must be a non-empty string.`, "invalid_request_error", `tools.${index}.function.name`);
    }
    if (fn.description !== undefined && typeof fn.description !== "string") {
      throw new HttpError(400, `tools[${index}].function.description must be a string.`, "invalid_request_error", `tools.${index}.function.description`);
    }
    if (fn.parameters !== undefined && !isRecord(fn.parameters)) {
      throw new HttpError(400, `tools[${index}].function.parameters must be a JSON schema object.`, "invalid_request_error", `tools.${index}.function.parameters`);
    }
  });
}

function validateToolChoice(toolChoice: unknown): void {
  if (toolChoice === undefined) return;
  if (typeof toolChoice === "string") {
    if (["auto", "none", "required", "any"].includes(toolChoice)) return;
    throw new HttpError(400, "tool_choice must be 'auto', 'none', 'required', 'any', or a function choice object.", "invalid_request_error", "tool_choice");
  }
  if (isRecord(toolChoice) && toolChoice.type === "function" && isRecord(toolChoice.function) && typeof toolChoice.function.name === "string" && toolChoice.function.name.trim() !== "") {
    return;
  }
  throw new HttpError(400, "tool_choice must be 'auto', 'none', 'required', 'any', or a function choice object.", "invalid_request_error", "tool_choice");
}

function validateResponseFormat(format: unknown): void {
  if (format === undefined) return;
  if (!isRecord(format) || typeof format.type !== "string") {
    throw new HttpError(400, "response_format must be an object with a supported type.", "invalid_request_error", "response_format");
  }
  if (format.type === "text" || format.type === "json_object") return;
  if (format.type !== "json_schema") {
    throw new HttpError(400, "response_format.type is not supported.", "invalid_request_error", "response_format.type");
  }
  const jsonSchema = format.json_schema;
  if (!isRecord(jsonSchema) || typeof jsonSchema.name !== "string" || jsonSchema.name.trim() === "" || !isRecord(jsonSchema.schema)) {
    throw new HttpError(400, "response_format.json_schema must include name and schema.", "invalid_request_error", "response_format.json_schema");
  }
}

function isSupportedDataImageURL(url: string): boolean {
  const commaIndex = url.indexOf(",");
  if (!url.startsWith("data:") || commaIndex === -1) return false;
  const header = url.slice(5, commaIndex).toLowerCase();
  const data = url.slice(commaIndex + 1);
  return header.startsWith("image/") && header.endsWith(";base64") && data.length > 0;
}

// The backend caps prefix_hashes; send the deepest entries, which carry the
// most recent conversation state. A warm prefix older than 200 messages can
// fall outside the window, but that gap is ~10x beyond Anthropic's 19-block
// breakpoint lookback, so the truncated hit could not have been served warm
// anyway; estimates merely degrade to cold.
const PREFIX_HASHES_MAX_COUNT = 200;

export async function resolveRouter(args: {
  routerId: string;
  apiKey?: string;
  organizationId?: string;
  prefixHashes?: string[];
}): Promise<ResolvedRouter> {
  const identity = args.organizationId ? { organization_id: args.organizationId } : { api_key: args.apiKey };
  const body = {
    ...identity,
    ...(args.prefixHashes?.length
      ? { prefix_hashes: args.prefixHashes.slice(-PREFIX_HASHES_MAX_COUNT) }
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
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  return (await response.json()) as ResolvedRouter;
}

const SELECTOR_MAX_ATTEMPTS = 3;
const IMAGE_OMITTED_PLACEHOLDER = "<image omitted>";

export type SelectorRun = {
  decision: RoutingDecision;
  selectorModel: string;
  candidateModels: string[];
  selectorRequest: ChatCompletionRequest;
  outputText: string;
  usage: Record<string, unknown> | null;
  latencyMs: number;
};

export async function selectModel(args: {
  request: ChatCompletionRequest;
  candidateModels: string[];
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
  costEstimates?: CandidateCostEstimate[];
  sessionId?: string;
}): Promise<SelectorRun> {
  const selectorModel = process.env.DARI_ROUTING_SELECTOR_MODEL ?? "openai/gpt-5.4-nano";
  const selectorApiKey = process.env.DARI_ROUTING_SELECTOR_API_KEY;
  if (!selectorApiKey) {
    throw new HttpError(500, "DARI_ROUTING_SELECTOR_API_KEY is not configured.", "configuration_error");
  }

  const startedAt = Date.now();
  let messages = selectorSafeMessages(args.request.messages ?? []);
  let selectorRequest = buildSelectorRequest({ ...args, selectorModel, messages });

  let message: Record<string, unknown> | null = null;
  for (let attempt = 1; attempt <= SELECTOR_MAX_ATTEMPTS; attempt += 1) {
    try {
      message = await completeModel({
        model: selectorModel,
        request: selectorRequest,
        apiKey: selectorApiKey,
        sessionId: args.sessionId,
      });
    } catch {
      throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
    }
    if (message.stopReason !== "error" && message.stopReason !== "aborted") break;

    const errorText = typeof message.errorMessage === "string" ? message.errorMessage : "";
    const trimmed =
      attempt < SELECTOR_MAX_ATTEMPTS
        ? await truncateForContextError(messages, errorText, selectorModel)
        : null;
    if (trimmed === null) {
      throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
    }
    messages = trimmed;
    selectorRequest = buildSelectorRequest({ ...args, selectorModel, messages });
  }
  if (message === null) {
    throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
  }

  const text = assistantText(message);
  const parsed = parseDecision(text);
  if (!args.candidateModels.includes(parsed.selectedModel)) {
    throw new HttpError(502, "Selector returned a model outside this router's enabled models.", "selector_invalid_model");
  }
  return {
    decision: parsed,
    selectorModel,
    candidateModels: args.candidateModels,
    selectorRequest,
    outputText: text,
    usage: isRecord(message.usage) ? message.usage : null,
    latencyMs: Date.now() - startedAt,
  };
}

function buildSelectorRequest(args: {
  request: ChatCompletionRequest;
  candidateModels: string[];
  evals?: RouterEval[];
  previousDecision?: PreviousDecision;
  costEstimates?: CandidateCostEstimate[];
  selectorModel: string;
  messages: ChatMessage[];
}): ChatCompletionRequest {
  return {
    model: args.selectorModel,
    messages: [
      {
        role: "system",
        content: [
          "You are Dari's model router.",
          "Pick exactly one candidate model for the user's request.",
          "Use imported eval scorecards as benchmark evidence when relevant.",
          "First make sure the selected model can reasonably handle the task — capability is never traded away for cost.",
          "When several candidates are viable on that criterion, use cost_estimates as the deciding factor between them. For cost comparisons, fixed_turn_cost_estimate.total_cost_usd is the primary metric whenever it is present; it estimates a fixed request-count agent loop from this decision point using current cache warmth, provider cache rules, cache hit probabilities, and output tokens folded into later requests. Candidates with fixed_turn_cost_estimate are the preferred cost-comparison pool when capability is otherwise comparable. Do not rank candidates by output_cost_per_mtok or est_input_cost_usd ahead of fixed_turn_cost_estimate.total_cost_usd. Do not discard those estimates just because some candidates lack them. For candidates without fixed_turn_cost_estimate, use est_input_cost_usd and output_cost_per_mtok as fallback cost evidence, and select such a candidate only when its capability and fallback pricing make it a better fit than candidates with fixed-turn estimates.",
          "Prefer previous_decision.model when the task hasn't changed.",
          "Return JSON matching the provided schema.",
          "selected_model must exactly match one candidate.",
        ].join("\n"),
      },
      {
        role: "user",
        content: JSON.stringify({
          candidate_models: args.candidateModels,
          imported_evals: formatImportedEvals(args.evals ?? [], args.candidateModels),
          instructions: args.request.routing?.instructions ?? null,
          previous_decision: args.previousDecision ?? null,
          cost_estimates: args.costEstimates ?? null,
          messages: args.messages,
        }),
      },
    ],
    temperature: 0,
    max_tokens: SELECTOR_MAX_OUTPUT_TOKENS,
    // The selector is an internal fixed-purpose JSON pick with a tight output
    // budget; it must not inherit the client-facing implicit-medium reasoning
    // default (medium reasoning eats SELECTOR_MAX_OUTPUT_TOKENS before the
    // decision is emitted). Selector models must support a true off mode.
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
            reason: { type: "string" },
          },
          required: ["selected_model", "reason"],
        },
      },
    },
  };
}

// Selector-serialization only: the hash chain and the provider call use the
// raw content, so a changed image still predicts (and causes) a cache miss,
// while the selector's own prompt stays byte-stable regardless of image
// bytes and keeps cache-hitting.
export function selectorSafeMessages(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((message) => {
    if (!Array.isArray(message.content)) return message;
    return {
      ...message,
      content: message.content.map((part) =>
        isRecord(part) && part.type === "image_url"
          ? { type: "image_url", image_url: { url: IMAGE_OMITTED_PLACEHOLDER } }
          : part
      ),
    };
  });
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

function formatImportedEvals(evals: RouterEval[], candidateModels: string[]): Array<Record<string, unknown>> {
  const candidateSet = new Set(candidateModels);
  return evals
    .map((evalCard) => ({
      id: evalCard.id,
      name: evalCard.name,
      description: evalCard.description ?? null,
      min_score: evalCard.min_score,
      max_score: evalCard.max_score,
      source: evalCard.source_kind,
      scores: evalCard.scores
        .filter((score) => candidateSet.has(score.model_id))
        .map((score) => ({
          model_id: score.model_id,
          score: score.score,
          notes: score.notes ?? null,
        })),
    }))
    .filter((evalCard) => evalCard.scores.length > 0);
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

function parseDecision(text: string): RoutingDecision {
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
  const reason = typeof record.reason === "string" ? record.reason.trim() : "";
  return {
    selectedModel: record.selected_model,
    reason: reason || `Selector selected ${record.selected_model}; no reason was provided.`,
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

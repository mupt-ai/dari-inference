import { HttpError } from "./errors";
import { providerForModel, requireCandidateModels } from "./model";
import { completeModel } from "./pi";
import type { ChatCompletionRequest, ChatMessage, ResolvedRouter, RouterEval, RoutingDecision } from "./types";

export function validateRoutingRequest(request: ChatCompletionRequest, enabledModels: string[]): string[] {
  if (request.model !== "dari/routing") {
    throw new HttpError(400, "Only model 'dari/routing' is supported.", "unsupported_model", "model");
  }
  if (!Array.isArray(request.messages) || request.messages.length === 0) {
    throw new HttpError(400, "messages must include at least one message.", "invalid_request_error", "messages");
  }
  validateMessages(request.messages);
  return requireCandidateModels(enabledModels);
}

function validateMessages(messages: ChatMessage[]): void {
  messages.forEach((message, messageIndex) => {
    if (!["system", "developer", "user", "assistant", "tool"].includes(message.role)) {
      throw new HttpError(400, `Unsupported message role at messages[${messageIndex}].role.`, "invalid_request_error", `messages.${messageIndex}.role`);
    }
    const content = message.content;
    if (!Array.isArray(content)) return;
    content.forEach((part, partIndex) => {
      if (part.type !== "text" && part.type !== "image_url") {
        throw new HttpError(400, `Unsupported content part at messages[${messageIndex}].content[${partIndex}].`, "invalid_request_error", `messages.${messageIndex}.content.${partIndex}.type`);
      }
      if (part.type === "image_url") {
        const imageUrl = part.image_url;
        const url = isRecord(imageUrl) && typeof imageUrl.url === "string" ? imageUrl.url : "";
        if (!isSupportedDataImageURL(url)) {
          throw new HttpError(400, `Unsupported image_url at messages[${messageIndex}].content[${partIndex}]; use a base64 data URL.`, "invalid_request_error", `messages.${messageIndex}.content.${partIndex}.image_url`);
        }
      }
    });
  });
}

function isSupportedDataImageURL(url: string): boolean {
  const commaIndex = url.indexOf(",");
  if (!url.startsWith("data:") || commaIndex === -1) return false;
  const header = url.slice(5, commaIndex).toLowerCase();
  const data = url.slice(commaIndex + 1);
  return header.startsWith("image/") && header.endsWith(";base64") && data.length > 0;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export async function resolveRouter(args: {
  routerId: string;
  apiKey?: string;
  organizationId?: string;
}): Promise<ResolvedRouter> {
  const baseUrl = process.env.DARI_BACKEND_INTERNAL_URL;
  const internalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;
  if (!baseUrl) throw new HttpError(500, "DARI_BACKEND_INTERNAL_URL is not configured.", "configuration_error");
  if (!internalToken) throw new HttpError(500, "DARI_ROUTING_INTERNAL_TOKEN is not configured.", "configuration_error");
  const body = args.organizationId ? { organization_id: args.organizationId } : { api_key: args.apiKey };

  const response = await fetch(`${baseUrl.replace(/\/$/, "")}/internal/routing/routers/${encodeURIComponent(args.routerId)}/resolve`, {
    method: "POST",
    headers: {
      "Accept": "application/json",
      "Content-Type": "application/json",
      "X-Dari-Internal-Token": internalToken,
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    if (response.status === 401) {
      throw new HttpError(401, "Missing or invalid router/API key.", "routing_key_resolution_failed");
    }
    throw new HttpError(502, "Router resolution failed.", "routing_key_resolution_failed");
  }
  return (await response.json()) as ResolvedRouter;
}

export async function selectModel(args: {
  request: ChatCompletionRequest;
  candidateModels: string[];
  evals?: RouterEval[];
}): Promise<RoutingDecision> {
  const selectorModel = process.env.DARI_ROUTING_SELECTOR_MODEL ?? "openai/gpt-5.4-nano";
  const selectorApiKey = process.env.DARI_ROUTING_SELECTOR_API_KEY;
  if (!selectorApiKey) {
    throw new HttpError(500, "DARI_ROUTING_SELECTOR_API_KEY is not configured.", "configuration_error");
  }

  const selectorRequest: ChatCompletionRequest = {
    model: selectorModel,
    messages: [
      {
        role: "system",
        content: [
          "You are Dari's model router.",
          "Pick exactly one candidate model for the user's request.",
          "Use imported eval scorecards as benchmark evidence when relevant.",
          "Return JSON matching the provided schema.",
          "selected_model must exactly match one candidate.",
        ].join("\n"),
      },
      {
        role: "user",
        content: JSON.stringify({
          candidate_models: args.candidateModels,
          imported_evals: formatImportedEvals(args.evals ?? []),
          instructions: args.request.routing?.instructions ?? null,
          messages: args.request.messages,
        }),
      },
    ],
    temperature: 0,
    max_tokens: 300,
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

  const message = await completeModel({ model: selectorModel, request: selectorRequest, apiKey: selectorApiKey });
  if (message.stopReason === "error" || message.stopReason === "aborted") {
    throw new HttpError(502, "Selector request failed.", "selector_execution_failed");
  }
  const text = assistantText(message);
  const parsed = parseDecision(text);
  if (!args.candidateModels.includes(parsed.selectedModel)) {
    throw new HttpError(502, "Selector returned a model outside this router's enabled models.", "selector_invalid_model");
  }
  return parsed;
}

export function providerKeyForSelectedModel(args: {
  selectedModel: string;
  credentials: ResolvedRouter;
}): string {
  const provider = providerForModel(args.selectedModel);
  const key = args.credentials.provider_keys[provider];
  if (!key) {
    const source = args.credentials.provider_key_sources?.[provider] ?? "user";
    const prefix = source === "managed" ? "Dari-managed" : "stored";
    throw new HttpError(401, `No ${prefix} ${providerLabel(provider)} provider key is configured for this router.`, "missing_provider_key");
  }
  return key;
}

function formatImportedEvals(evals: RouterEval[]): Array<Record<string, unknown>> {
  return evals.filter((evalCard) => evalCard.scores.length > 0).map((evalCard) => ({
    id: evalCard.id,
    name: evalCard.name,
    description: evalCard.description ?? null,
    metric: evalCard.metric_name,
    unit: evalCard.metric_unit ?? null,
    higher_is_better: evalCard.higher_is_better,
    source: evalCard.source_kind,
    scores: evalCard.scores.map((score) => ({
      model_id: score.model_id,
      score: score.score,
      notes: score.notes ?? null,
    })),
  }));
}

function assistantText(message: Record<string, unknown>): string {
  const content = message.content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null && !Array.isArray(item))
    .filter((item) => item.type === "text" && typeof item.text === "string")
    .map((item) => String(item.text))
    .join("");
}

function parseDecision(text: string): RoutingDecision {
  const trimmed = text.trim().replace(/^```json\s*/i, "").replace(/^```\s*/i, "").replace(/```$/i, "").trim();
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch (error) {
    throw new HttpError(502, "Selector returned invalid JSON.", "selector_invalid_json");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new HttpError(502, "Selector returned invalid routing decision.", "selector_invalid_response");
  }
  const record = parsed as Record<string, unknown>;
  if (typeof record.selected_model !== "string" || record.selected_model === "") {
    throw new HttpError(502, "Selector response missing selected_model.", "selector_invalid_response");
  }
  return {
    selectedModel: record.selected_model,
    reason: typeof record.reason === "string" ? record.reason : "",
  };
}

function providerLabel(provider: string): string {
  if (provider === "openai") return "OpenAI";
  if (provider === "anthropic") return "Anthropic";
  if (provider === "openrouter") return "OpenRouter";
  return provider;
}

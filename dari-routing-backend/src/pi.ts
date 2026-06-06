import { nativeModelId, providerForModel } from "./model";
import type { ChatCompletionRequest, ChatMessage, ResponseFormat } from "./types";

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
const OPENAI_BASE_URL = "https://api.openai.com/v1";
const ANTHROPIC_BASE_URL = "https://api.anthropic.com";
const DEFAULT_OPENAI_RESPONSES_REASONING = "low";

type PiAi = {
  completeSimple: (model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) => Promise<Record<string, unknown>>;
  streamSimple: (model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) => AsyncIterable<Record<string, unknown>>;
  getModel?: (provider: string, id: string) => Record<string, unknown> | undefined;
};

let piAiPromise: Promise<PiAi> | null = null;

async function piAi(): Promise<PiAi> {
  piAiPromise ??= import("@mupt-ai/pi-ai") as unknown as Promise<PiAi>;
  return piAiPromise;
}

export async function completeModel(args: {
  model: string;
  request: ChatCompletionRequest;
  apiKey: string;
}): Promise<Record<string, unknown>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model);
  return await pi.completeSimple(
    model,
    buildContext(args.request),
    buildOptions(args.request, args.apiKey, model)
  );
}

export async function streamModel(args: {
  model: string;
  request: ChatCompletionRequest;
  apiKey: string;
}): Promise<AsyncIterable<Record<string, unknown>>> {
  const pi = await piAi();
  const model = buildModel(pi, args.model);
  return pi.streamSimple(
    model,
    buildContext(args.request),
    buildOptions(args.request, args.apiKey, model)
  );
}

export function buildContext(request: ChatCompletionRequest): Record<string, unknown> {
  const systemParts: string[] = [];
  const messages: Array<Record<string, unknown>> = [];
  const toolNamesById = new Map<string, string>();
  const timestamp = Date.now();

  for (const message of request.messages ?? []) {
    if (message.role === "system") {
      const text = messageText(message);
      if (text) systemParts.push(text);
      continue;
    }
    if (message.role === "user") {
      messages.push({ role: "user", content: userContent(message.content), timestamp });
    } else if (message.role === "assistant") {
      const content = assistantContent(message);
      rememberToolCallNames(toolNamesById, content);
      messages.push({
        role: "assistant",
        content,
        api: "openai-compatible-history",
        provider: "openai-compatible-history",
        model: "unknown",
        usage: zeroUsage(),
        stopReason: "stop",
        timestamp,
      });
    } else if (message.role === "tool") {
      const toolCallId = message.tool_call_id ?? "";
      messages.push({
        role: "toolResult",
        toolCallId,
        toolName: toolNamesById.get(toolCallId) ?? "tool",
        content: toolResultContent(message.content),
        isError: false,
        timestamp,
      });
    }
  }

  const context: Record<string, unknown> = { messages };
  if (systemParts.length > 0) context.systemPrompt = systemParts.join("\n\n");
  if (request.tools?.length) context.tools = request.tools.map(openAiToolToPiTool);
  return context;
}

function buildModel(pi: PiAi, modelId: string): Record<string, unknown> {
  const provider = providerForModel(modelId);
  const nativeId = nativeModelId(modelId);
  const registered = pi.getModel?.(provider, nativeId) ?? pi.getModel?.(provider, modelId);
  const id = registered?.id ?? (provider === "anthropic" ? nativeId.replace(/(?<=\d)\.(?=\d)/g, "-") : nativeId);
  return {
    ...(registered ?? {}),
    id,
    name: registered?.name ?? id,
    provider,
    api: registered?.api ?? defaultApi(provider),
    baseUrl: registered?.baseUrl ?? defaultBaseUrl(provider),
    reasoning: registered?.reasoning ?? false,
    input: registered?.input ?? ["text"],
    cost: registered?.cost ?? { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: registered?.contextWindow ?? 128000,
    maxTokens: registered?.maxTokens ?? 16384,
  };
}

function defaultApi(provider: string): string {
  if (provider === "openai") return "openai-responses";
  if (provider === "anthropic") return "anthropic-messages";
  return "openai-completions";
}

function defaultBaseUrl(provider: string): string {
  if (provider === "openai") return OPENAI_BASE_URL;
  if (provider === "anthropic") return ANTHROPIC_BASE_URL;
  return OPENROUTER_BASE_URL;
}

function buildOptions(request: ChatCompletionRequest, apiKey: string, model: Record<string, unknown>): Record<string, unknown> {
  const options: Record<string, unknown> = {
    apiKey,
    maxRetries: 0,
    timeoutMs: 1800_000,
    metadata: {
      ...(request.metadata ?? {}),
      ...(request.user ? { user: request.user } : {}),
    },
  };
  if (request.temperature !== undefined) options.temperature = request.temperature;
  if (request.top_p !== undefined) options.topP = request.top_p;
  if (request.max_completion_tokens !== undefined || request.max_tokens !== undefined) {
    options.maxTokens = request.max_completion_tokens ?? request.max_tokens;
  }
  if (request.stop !== undefined) options.stop = request.stop;
  if (request.tool_choice !== undefined) options.toolChoice = request.tool_choice;
  if (request.response_format !== undefined) options.responseFormat = responseFormat(request.response_format);
  if (needsDefaultReasoning(model)) options.reasoning = DEFAULT_OPENAI_RESPONSES_REASONING;
  return options;
}

function responseFormat(format: ResponseFormat): Record<string, unknown> {
  if (format.type !== "json_schema") return format;
  return {
    type: "json_schema",
    jsonSchema: format.json_schema,
  };
}

function needsDefaultReasoning(model: Record<string, unknown>): boolean {
  if (model.api !== "openai-responses" || model.reasoning !== true) return false;
  const thinkingLevelMap = isRecord(model.thinkingLevelMap) ? model.thinkingLevelMap : {};
  return !("off" in thinkingLevelMap);
}

function userContent(value: ChatMessage["content"]): unknown {
  if (value === undefined || value === null) return "";
  if (typeof value === "string") return value;
  return value.map(contentPartToPi);
}

function rememberToolCallNames(toolNamesById: Map<string, string>, content: Array<Record<string, unknown>>): void {
  for (const item of content) {
    if (item.type !== "toolCall" || typeof item.id !== "string" || !item.id) continue;
    if (typeof item.name === "string" && item.name) toolNamesById.set(item.id, item.name);
  }
}

function assistantContent(message: ChatMessage): Array<Record<string, unknown>> {
  const content: Array<Record<string, unknown>> = [];
  const text = messageText(message);
  if (text) content.push({ type: "text", text });
  for (const call of message.tool_calls ?? []) {
    const fn = call.function;
    if (!isRecord(fn)) continue;
    content.push({
      type: "toolCall",
      id: typeof call.id === "string" ? call.id : "",
      name: typeof fn.name === "string" ? fn.name : "tool",
      arguments: parseToolArguments(fn.arguments),
    });
  }
  return content.length ? content : [{ type: "text", text: "" }];
}

function toolResultContent(value: ChatMessage["content"]): Array<Record<string, unknown>> {
  if (value === undefined || value === null) return [];
  if (typeof value === "string") return [{ type: "text", text: value }];
  return value.map(contentPartToPi);
}

function contentPartToPi(part: Record<string, unknown>): Record<string, unknown> {
  if (part.type === "text" && typeof part.text === "string") return { type: "text", text: part.text };
  if (part.type === "image_url" && isRecord(part.image_url) && typeof part.image_url.url === "string") {
    const [header, data] = part.image_url.url.split(",", 2);
    const mime = header?.startsWith("data:") ? header.slice(5).replace(/;base64$/, "") : "image/png";
    return { type: "image", mimeType: mime, data: data ?? "" };
  }
  return { type: "text", text: "" };
}

function openAiToolToPiTool(tool: Record<string, unknown>): Record<string, unknown> {
  const fn = tool.function;
  if (!isRecord(fn)) return tool;
  return {
    name: typeof fn.name === "string" ? fn.name : "tool",
    description: typeof fn.description === "string" ? fn.description : "",
    parameters: isRecord(fn.parameters) ? fn.parameters : { type: "object", properties: {} },
  };
}

function messageText(message: ChatMessage): string {
  if (typeof message.content === "string") return message.content;
  if (!Array.isArray(message.content)) return "";
  return message.content
    .filter((part) => part.type === "text" && typeof part.text === "string")
    .map((part) => String(part.text))
    .join("\n");
}

function parseToolArguments(value: unknown): Record<string, unknown> {
  if (isRecord(value)) return value;
  if (typeof value !== "string" || value.trim() === "") return {};
  try {
    const parsed = JSON.parse(value);
    return isRecord(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function zeroUsage(): Record<string, unknown> {
  return { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

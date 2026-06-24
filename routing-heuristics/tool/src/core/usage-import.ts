import type { ImportedUsage } from "./types";

type AnyRecord = Record<string, unknown>;

export function parseUsagePayload(input: string): ImportedUsage {
  const parsed = JSON.parse(input) as unknown;
  const root = asRecord(parsed);
  if (!root) {
    throw new Error("Usage payload must be a JSON object.");
  }
  const response = asRecord(root.response) ?? root;
  const usage = asRecord(response.usage) ?? asRecord(root.usage);
  if (!usage) {
    throw new Error("No usage object found. Paste a response object or an object with response.usage.");
  }

  const baseInputTokens = numberValue(usage.prompt_tokens) ?? numberValue(usage.input_tokens);
  const completionTokens = numberValue(usage.completion_tokens) ?? numberValue(usage.output_tokens);
  const promptDetails = asRecord(usage.prompt_tokens_details);
  const inputDetails = asRecord(usage.input_tokens_details);
  const cachedTokens =
    numberValue(promptDetails?.cached_tokens) ??
    numberValue(inputDetails?.cached_tokens) ??
    numberValue(usage.prompt_cache_hit_tokens);
  const cacheReadTokens = numberValue(usage.cache_read_input_tokens);
  const cacheCreationTokens = numberValue(usage.cache_creation_input_tokens);
  const promptTokens =
    cacheReadTokens !== undefined || cacheCreationTokens !== undefined
      ? (baseInputTokens ?? 0) + (cacheReadTokens ?? 0) + (cacheCreationTokens ?? 0)
      : baseInputTokens;
  const model = stringValue(response.model) ?? stringValue(root.model) ?? stringValue(asRecord(root.request)?.model);

  return {
    model,
    provider: providerFromModel(model, root),
    promptTokens,
    completionTokens,
    cachedTokens,
    cacheReadTokens,
    cacheCreationTokens,
    rawFormat: inferFormat(response, usage)
  };
}

export function estimateMessagesTokens(input: string): number | null {
  try {
    const parsed = JSON.parse(input) as unknown;
    const root = asRecord(parsed);
    if (!root) return null;
    const request = asRecord(root.request) ?? root;
    const messages = Array.isArray(request.messages) ? request.messages : null;
    if (!messages) return null;
    const text = messages
      .map((message) => {
        const record = asRecord(message);
        const content = record?.content;
        if (typeof content === "string") return content;
        if (Array.isArray(content)) {
          return content
            .map((part) => {
              const partRecord = asRecord(part);
              return typeof partRecord?.text === "string" ? partRecord.text : "";
            })
            .join("\n");
        }
        return "";
      })
      .join("\n");
    return Math.max(1, Math.round(text.length / 4));
  } catch {
    return null;
  }
}

function inferFormat(response: AnyRecord, usage: AnyRecord): string {
  if (asRecord(usage.input_tokens_details)?.cached_tokens !== undefined) return "openai.responses";
  if (usage.cache_read_input_tokens !== undefined) return "anthropic.messages";
  if (usage.prompt_cache_hit_tokens !== undefined) return "deepseek.native";
  if (response.object === "chat.completion") return "openai-compatible.chat";
  return "unknown";
}

function providerFromModel(model: string | undefined, root: AnyRecord): ImportedUsage["provider"] {
  const explicit = stringValue(root.provider);
  if (explicit === "openrouter") return "openrouter";
  if (!model) return "unknown";
  if (model.includes("baseten") || model.includes("DeepSeek-V4-Pro") || model.includes("GLM-5.2")) return "baseten";
  if (model.startsWith("claude") || model.includes("anthropic/claude")) return "anthropic";
  if (model.startsWith("gpt") || model.startsWith("openai/")) return "openai";
  return "unknown";
}

function asRecord(value: unknown): AnyRecord | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as AnyRecord) : null;
}

function numberValue(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

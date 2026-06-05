import type { RoutingGeneration } from "@/lib/generations";
import { formatProviderName } from "@/lib/model-catalog";

export type GenerationRowModel = {
  model: string;
  provider: string;
  input: string;
  output: string;
  usageType: string;
};

export function generationRowModel(
  generation: RoutingGeneration
): GenerationRowModel {
  const primaryCall = generation.provider_calls[0] ?? null;
  const provider = primaryCall?.provider ?? providerFromModel(generation);
  return {
    model: displayModel(generation.selected_model ?? generation.requested_model),
    provider: provider === null ? "-" : formatProviderName(provider),
    input: formatTokenCount(generation.prompt_tokens),
    output: formatTokenCount(generation.completion_tokens),
    usageType: generation.stream ? "Streaming" : "Non-streaming",
  };
}

export function displayModel(model: string): string {
  const withoutOpenRouter = model.startsWith("openrouter/")
    ? model.slice("openrouter/".length)
    : model;
  const lastSegment = withoutOpenRouter.split("/").at(-1) ?? withoutOpenRouter;
  return titleCaseModel(lastSegment);
}

export function formatTokenCount(value: number | null): string {
  return value === null ? "-" : value.toLocaleString();
}

export function formatJson(value: Record<string, unknown> | null): string {
  return value === null ? "-" : JSON.stringify(value, null, 2);
}

function providerFromModel(generation: RoutingGeneration): string | null {
  const model = generation.selected_model ?? generation.requested_model;
  if (model.startsWith("openrouter/")) return "openrouter";
  const provider = model.split("/")[0];
  return provider || null;
}

function titleCaseModel(value: string): string {
  return value
    .split("-")
    .filter(Boolean)
    .map((part) => {
      const normalized = part.toLowerCase();
      if (normalized === "gpt") return "GPT";
      if (normalized === "api") return "API";
      if (/^o\d/.test(normalized)) return normalized;
      return normalized.charAt(0).toUpperCase() + normalized.slice(1);
    })
    .join("-");
}

export type RouterModel = {
  id: string;
  cost: {
    input: number;
    output: number;
  };
};

export const ROUTER_MODEL_GROUPS = [
  {
    provider: "openai",
    models: [
      model("openai/gpt-5.5-pro", 30, 180),
      model("openai/gpt-5.5", 5, 30),
      model("openai/o3", 2, 8),
      model("openai/o4-mini", 1.1, 4.4),
      model("openai/gpt-5.4-mini", 0.75, 4.5),
      model("openai/gpt-5.4-nano", 0.2, 1.25),
    ],
  },
  {
    provider: "anthropic",
    models: [
      model("anthropic/claude-opus-4-8", 5, 25),
      model("anthropic/claude-sonnet-4-6", 3, 15),
      model("anthropic/claude-haiku-4-5", 1, 5),
    ],
  },
  {
    provider: "openrouter",
    models: [
      model("openrouter/google/gemini-3.1-pro-preview", 2, 12),
      model("openrouter/google/gemini-3.5-flash", 1.5, 9),
      model("openrouter/x-ai/grok-4.3", 1.25, 2.5),
      model("openrouter/qwen/qwen3.7-max", 1.25, 3.75),
      model("openrouter/deepseek/deepseek-v4-pro", 0.435, 0.87),
      model("openrouter/moonshotai/kimi-k2.6", 0.684, 3.42),
    ],
  },
] as const;

export const PROVIDER_LABELS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
};

function model(id: string, input: number, output: number): RouterModel {
  return { id, cost: { input, output } };
}

export function providerForModel(model: string): string {
  if (model.startsWith("openai/")) return "openai";
  if (model.startsWith("anthropic/")) return "anthropic";
  return "openrouter";
}

export function providerLabel(provider: string): string {
  return PROVIDER_LABELS[provider] ?? provider;
}

export function shortModelName(model: string): string {
  const slash = model.indexOf("/");
  return slash === -1 ? model : model.slice(slash + 1);
}

export function modelCostLabel(model: RouterModel): string {
  return `In ${formatCost(model.cost.input)}/M · Out ${formatCost(model.cost.output)}/M`;
}

function formatCost(value: number): string {
  return `$${value.toLocaleString(undefined, {
    maximumFractionDigits: value < 1 ? 3 : 2,
  })}`;
}


import type { ModelInfo } from "@/lib/models";
import { formatUsd } from "@/lib/utils";

export type ModelSortKey = "price_asc" | "price_desc" | "context_desc";

export const MODEL_SORT_OPTIONS: Array<{ label: string; value: ModelSortKey }> =
  [
    { label: "Pricing: Low to High", value: "price_asc" },
    { label: "Pricing: High to Low", value: "price_desc" },
    { label: "Context: High to Low", value: "context_desc" },
  ];

type ModelCatalogFilters = {
  provider: string;
  query: string;
  sortKey: ModelSortKey;
};

export function filterAndSortModels(
  models: ModelInfo[],
  filters: ModelCatalogFilters
): ModelInfo[] {
  const normalizedQuery = filters.query.trim().toLowerCase();
  const filtered = models.filter((model) => {
    if (filters.provider !== "all" && model.provider !== filters.provider) {
      return false;
    }
    if (!normalizedQuery) return true;
    return [
      model.id,
      model.name,
      model.provider,
      model.model_id,
      model.api,
      model.owned_by,
    ]
      .join(" ")
      .toLowerCase()
      .includes(normalizedQuery);
  });

  return filtered.sort((left, right) => {
    switch (filters.sortKey) {
      case "price_asc":
        return compareModelPrice(left, right, "asc");
      case "price_desc":
        return compareModelPrice(left, right, "desc");
      case "context_desc":
        return (
          right.context_window - left.context_window ||
          left.id.localeCompare(right.id)
        );
    }
  });
}

export function formatInteger(value: number): string {
  return value.toLocaleString();
}

export function formatCompactContext(value: number): string {
  if (value >= 1_000_000) return `${formatCompactNumber(value / 1_000_000)}M`;
  if (value >= 1_000) return `${formatCompactNumber(value / 1_000)}K`;
  return formatInteger(value);
}

export function formatModelPrice(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "variable";
  if (value === 0) return "$0/M";
  return `${formatUsd(value, 4)}/M`;
}

export function formatProviderName(provider: string): string {
  switch (provider) {
    case "anthropic":
      return "Anthropic";
    case "openai":
      return "OpenAI";
    case "openrouter":
      return "OpenRouter";
    default:
      return provider;
  }
}

function compareModelPrice(
  left: ModelInfo,
  right: ModelInfo,
  direction: "asc" | "desc"
): number {
  const leftPrice = modelPrice(left);
  const rightPrice = modelPrice(right);
  if (leftPrice === null && rightPrice === null) {
    return left.id.localeCompare(right.id);
  }
  if (leftPrice === null) return 1;
  if (rightPrice === null) return -1;
  const delta =
    direction === "asc" ? leftPrice - rightPrice : rightPrice - leftPrice;
  return delta || left.id.localeCompare(right.id);
}

function modelPrice(model: ModelInfo): number | null {
  if (model.pricing.input < 0 || model.pricing.output < 0) return null;
  return model.pricing.input + model.pricing.output;
}

function formatCompactNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

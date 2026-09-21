import type { RouterModel, SubscriptionFallbackModel } from "./auth";
import { THINKING_LEVEL_OPTIONS, type ReasoningEffort } from "./reasoning";
import {
  selectedOffering,
  type CanonicalModelOffering,
  type CanonicalModelRow,
} from "./routerModelProviderSelection";

// Model providers whose personal subscriptions a router may serve through.
export const SUBSCRIPTION_FALLBACK_PROVIDERS = ["anthropic", "openai"] as const;

// The offering a fallback executes on: its saved provider, else the model's
// default offering.
export function subscriptionFallbackOffering(
  row: CanonicalModelRow | undefined,
  fallback: SubscriptionFallbackModel | undefined,
): CanonicalModelOffering | undefined {
  if (!row) return undefined;
  return selectedOffering(row, fallback?.provider ?? undefined) ?? row.offerings[0];
}

export function supportedThinkingLevels(model: RouterModel | undefined) {
  return THINKING_LEVEL_OPTIONS.filter(
    (level) =>
      model?.supported_thinking_levels == null ||
      model.supported_thinking_levels.includes(level.value),
  );
}

// A fallback runs with exactly one thinking level: the model's default when
// the current one is unsupported.
export function fallbackThinkingLevel(
  model: RouterModel | undefined,
  current: ReasoningEffort | null | undefined,
): ReasoningEffort | null {
  const supported = supportedThinkingLevels(model).map((level) => level.value);
  if (current && supported.includes(current)) return current;
  if (model?.default_thinking_level && supported.includes(model.default_thinking_level)) {
    return model.default_thinking_level;
  }
  return supported[0] ?? null;
}

export function subscriptionFallbackFor(
  row: CanonicalModelRow,
  offering: CanonicalModelOffering,
  current?: SubscriptionFallbackModel,
): SubscriptionFallbackModel {
  const model = offering.model;
  return {
    model: row.id,
    provider: model.provider,
    thinking_level: fallbackThinkingLevel(model, current?.thinking_level),
    fast_mode: Boolean(current?.fast_mode && model.supports_fast_mode),
  };
}

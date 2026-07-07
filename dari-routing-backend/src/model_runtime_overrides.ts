import type { ModelPricing } from "./cost";
import { isRecord } from "./types";

const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  "anthropic/claude-fable-5": 1_000_000,
};

// Live-provider validation (investigations/provider-cache-confirmation-2026-07-07*
// and router-path-cache-validation-2026-07-07) showed these providers reject
// reasoning_effort=minimal even though the Pi registry advertises it. Override
// so the router filters `minimal` before provider execution instead of
// surfacing a provider 400.
const MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES: Record<string, string[]> = {
  "anthropic/claude-fable-5": ["medium", "high", "xhigh"],
  "openai/o3": ["off", "low", "medium", "high"],
  "openai/o4-mini": ["off", "low", "medium", "high"],
  "openai/gpt-5.4-mini": ["off", "low", "medium", "high", "xhigh"],
  "openai/gpt-5.4-nano": ["off", "low", "medium", "high", "xhigh"],
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": ["off", "low", "medium", "high"],
  "fireworks/deepseek-ai/DeepSeek-V4-Flash": ["off", "low", "medium", "high"],
  "fireworks/zai-org/GLM-5.2": ["off", "low", "medium", "high"],
};

const FIREWORKS_GLM_5_2_PRICING: ModelPricing = {
  input: 1.4,
  output: 4.4,
  cacheRead: 0.14,
  cacheWrite: 0,
};

export type ReasoningCacheScope = "effort_keyed" | "shared";

// How a model's provider prompt cache behaves when the reasoning payload
// changes between otherwise identical requests, from live-provider and
// router-path validation (investigations/provider-cache-confirmation-2026-07-07*
// and router-path-cache-validation-2026-07-07):
//   effort_keyed - each effective reasoning effort warms its own cache
//                  partition; switching effort misses/rewrites, switching back
//                  reuses that effort's still-warm partition.
//   shared       - one cache partition regardless of reasoning effort.
// OpenAI reasoning models are effort_keyed (a first-ever effort missed a
// steady-warm prefix on every model tested). Anthropic models are effort_keyed
// because pi-ai places cache_control on message blocks, which Anthropic
// invalidates on thinking changes; budget-thinking Haiku would share under a
// system-block breakpoint, so revalidate its entry if pi-ai's Anthropic cache
// placement changes. Fireworks caching ignored reasoning entirely.
// Unlisted models default to effort_keyed: the safe direction is to
// under-claim warmth, never to price a cold prefix as a cache read.
const REASONING_CACHE_SCOPE: Record<string, ReasoningCacheScope> = {
  "openai/gpt-5.5": "effort_keyed",
  "openai/gpt-5.4-mini": "effort_keyed",
  "openai/gpt-5.4-nano": "effort_keyed",
  "openai/o3": "effort_keyed",
  "openai/o4-mini": "effort_keyed",
  "openai/gpt-4.1-mini": "shared", // single reasoning mode; nothing to key on
  "anthropic/claude-opus-4-8": "effort_keyed",
  "anthropic/claude-sonnet-4-6": "effort_keyed",
  "anthropic/claude-haiku-4-5": "effort_keyed", // via pi-ai message-block cache_control; see note above
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": "shared",
  "fireworks/deepseek-ai/DeepSeek-V4-Flash": "shared",
  "fireworks/zai-org/GLM-5.2": "shared",
};

export function reasoningCacheScope(modelId: string): ReasoningCacheScope {
  return REASONING_CACHE_SCOPE[modelId] ?? "effort_keyed";
}

export function contextWindowOverride(modelId: string): number | undefined {
  return MODEL_CONTEXT_OVERRIDES[modelId];
}

export function supportedThinkingLevelsOverride(modelId: string): string[] | undefined {
  return MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES[modelId];
}

export function pricingOverride(modelId: string, nativeId?: string): ModelPricing | null {
  if (
    modelId === "fireworks/zai-org/GLM-5.2" ||
    nativeId === "accounts/fireworks/models/glm-5p2" ||
    nativeId === "glm-5p2"
  ) {
    return FIREWORKS_GLM_5_2_PRICING;
  }
  return null;
}

export function runtimeCompat(provider: string, registered: Record<string, unknown> | undefined): unknown {
  if (provider !== "fireworks") return registered?.compat;
  // Fireworks needs two compat defaults pi-ai does not detect for it:
  // serverless cache hits ride on session-affinity headers pi-ai only sends
  // when compat asks for them, and several Fireworks chat templates (e.g.
  // DeepSeek) silently drop developer-role messages, so system prompts must
  // go out under the system role. Registry-declared compat keys still win.
  return {
    sendSessionAffinityHeaders: true,
    supportsDeveloperRole: false,
    ...(isRecord(registered?.compat) ? registered.compat : {}),
  };
}

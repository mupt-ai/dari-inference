import type { ModelPricing } from "./cost";
import { isRecord } from "./types";

const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  "anthropic/claude-fable-5": 1_000_000,
};

const MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES: Record<string, string[]> = {
  "anthropic/claude-fable-5": ["medium", "high", "xhigh"],
  "fireworks/zai-org/GLM-5.2": ["off", "minimal", "low", "medium", "high"],
};

const FIREWORKS_GLM_5_2_PRICING: ModelPricing = {
  input: 1.4,
  output: 4.4,
  cacheRead: 0.14,
  cacheWrite: 0,
};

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

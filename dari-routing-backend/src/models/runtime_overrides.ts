import { canonicalModelId, isRecord } from "@dari/router-core";

const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  // The selector is not one of the router's candidate model configs, so it
  // needs a local context window until the bundled Pi registry includes it.
  "openai/gpt-5.6-luna": 1_050_000,
};

// Models whose true non-reasoning mode is the provider-literal effort "none"
// rather than omitting the field. Live-validated: Fireworks DeepSeek thinks
// by default when the request carries no reasoning_effort (and pi-ai's
// completions path drops Dari's "off" before serializing), so a client's
// explicit off must be injected into the provider payload as
// reasoning_effort "none" (verified quiet: ~2 output tokens vs ~40 thinking).
// OpenAI gpt-5.x models need no entry: the pi-ai registry already maps their
// "off" to wire "none".
const MODEL_OFF_WIRE_NONE: ReadonlySet<string> = new Set([
  "fireworks/deepseek-ai/DeepSeek-V4-Pro",
  "fireworks/deepseek-ai/DeepSeek-V4-Flash",
]);

export function offRequiresWireNone(modelId: string): boolean {
  return MODEL_OFF_WIRE_NONE.has(canonicalModelId(modelId));
}

export function contextWindowOverride(modelId: string): number | undefined {
  return MODEL_CONTEXT_OVERRIDES[canonicalModelId(modelId)];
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

import { isRecord } from "./types";

const MODEL_CONTEXT_OVERRIDES: Record<string, number> = {
  "anthropic/claude-fable-5": 1_000_000,
};

// Live-provider validation (investigations/provider-cache-confirmation-2026-07-07*
// and router-path-cache-validation-2026-07-07) showed these providers reject
// reasoning_effort=minimal even though the Pi registry advertises it. Override
// so the router filters `minimal` before provider execution instead of
// surfacing a provider 400.
// o3/o4-mini additionally drop "off": they have no non-reasoning mode at all
// (explicit effort "none" is rejected live, and omitting the field still
// reasons at the provider default), so advertising "off" only produced
// provider 400s. Requests asking for off are filtered to models with a true
// quiet mode instead.
const MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES: Record<string, string[]> = {
  "anthropic/claude-fable-5": ["medium", "high", "xhigh"],
  "openai/o3": ["low", "medium", "high"],
  "openai/o4-mini": ["low", "medium", "high"],
  "openai/gpt-5.4-mini": ["off", "low", "medium", "high", "xhigh"],
  "openai/gpt-5.4-nano": ["off", "low", "medium", "high", "xhigh"],
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": ["off", "low", "medium", "high"],
  "fireworks/deepseek-ai/DeepSeek-V4-Flash": ["off", "low", "medium", "high"],
  "fireworks/zai-org/GLM-5.2": ["off", "low", "medium", "high"],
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

// providerForModel() lowercases the provider prefix, so override lookups must
// key on the same canonical spelling; the model segment stays case-sensitive
// (native ids can be), matching providerForModel semantics exactly.
function canonicalModelId(modelId: string): string {
  const slash = modelId.indexOf("/");
  if (slash <= 0) return modelId;
  return modelId.slice(0, slash).toLowerCase() + modelId.slice(slash);
}

export function reasoningCacheScope(modelId: string): ReasoningCacheScope {
  return REASONING_CACHE_SCOPE[canonicalModelId(modelId)] ?? "effort_keyed";
}

export function contextWindowOverride(modelId: string): number | undefined {
  return MODEL_CONTEXT_OVERRIDES[canonicalModelId(modelId)];
}

export function supportedThinkingLevelsOverride(modelId: string): string[] | undefined {
  return MODEL_SUPPORTED_THINKING_LEVEL_OVERRIDES[canonicalModelId(modelId)];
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

import { resolveJevConfig } from "@mupt-ai/dari-router/policy-engine";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { createGrpoPolicySelectorBackend } from "./grpo_policy";
import { createJevPolicySelectorBackend } from "./jev_policy";
import { createLlmSelectorBackend, type SelectorBackend } from "@mupt-ai/dari-gateway/strategies/routing";
import { withSelectorFallback } from "./selector_fallback";

// The last-resort LLM selector when both Dari's policy and Jev are down. It
// runs on the OpenAI selector key. Low effort keeps the fallback decision
// latency close to the policy's own.
const FALLBACK_SELECTOR_MODEL = "openai/gpt-6-luna";
const FALLBACK_SELECTOR_REASONING_EFFORT = "low";

// One selector chain serves every router: Dari's policy endpoint, then Jev,
// then GPT-6 Luna. Custom routers differ only in the rules their selector
// input carries.
export function selectorBackendFromEnvironment(
  env: Record<string, string | undefined>,
): SelectorBackend {
  const selectorApiKey = requiredEnvironmentValue(env, "DARI_ROUTING_SELECTOR_API_KEY");
  const jevApiKey = requiredEnvironmentValue(env, "DARI_ROUTING_JEV_API_KEY");
  // Jev filters eval cards before the chain selects; fallbacks reuse the
  // cards it kept.
  const evalRelevance = resolveJevConfig({ apiKey: jevApiKey });
  return withSelectorFallback(
    { ...dariPolicyBackendFromEnvironment(env), evalRelevance },
    createJevPolicySelectorBackend(evalRelevance),
    createLlmSelectorBackend({
      model: FALLBACK_SELECTOR_MODEL,
      apiKey: selectorApiKey,
      reasoningEffort: FALLBACK_SELECTOR_REASONING_EFFORT,
    }),
  );
}

/* The selector chain, or, when its settings are missing, a selector that fails
   every selection with the missing setting. Only `dari/routing` selects, so
   Dari Link and named models keep serving without it. */
export function selectorBackendOrUnconfigured(
  env: Record<string, string | undefined>,
): SelectorBackend {
  try {
    return selectorBackendFromEnvironment(env);
  } catch (error) {
    if (!(error instanceof HttpError) || error.code !== "configuration_error") throw error;
    console.error(`Routed requests fail until the selector is configured: ${error.message}`);
    // Every routed request asks for the lease menu before any hold, so it
    // fails here too rather than continuing on the previous decision.
    return {
      selectorModel: "unconfigured",
      supportsSpeculativeRouting: false,
      negotiatedLeaseTurns: () => Promise.reject(error),
      contextWindowChars: () => Promise.reject(error),
      select: () => Promise.reject(error),
    };
  }
}

function dariPolicyBackendFromEnvironment(
  env: Record<string, string | undefined>,
): SelectorBackend {
  return createGrpoPolicySelectorBackend({
    endpoint: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_ENDPOINT"),
    bearerToken: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_TOKEN"),
    model: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_MODEL"),
    maxPromptTokens: optionalPositiveInteger(
      env,
      "DARI_ROUTING_GRPO_POLICY_MAX_PROMPT_TOKENS",
    ),
    timeoutMs: optionalPositiveInteger(env, "DARI_ROUTING_GRPO_POLICY_TIMEOUT_MS"),
  });
}

function requiredEnvironmentValue(
  env: Record<string, string | undefined>,
  name: string,
): string {
  const value = env[name]?.trim();
  if (!value) throw configurationError(`${name} is required.`);
  return value;
}

function optionalPositiveInteger(
  env: Record<string, string | undefined>,
  name: string,
): number | undefined {
  const raw = env[name]?.trim();
  if (!raw) return undefined;
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw configurationError(`${name} must be a positive integer.`);
  }
  return value;
}

function configurationError(message: string): HttpError {
  return new HttpError(500, message, "configuration_error");
}

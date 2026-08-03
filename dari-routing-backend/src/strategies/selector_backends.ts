import { HttpError } from "../http/errors";
import { createGrpoPolicySelectorBackend } from "./grpo_policy";
import {
  createLlmSelectorBackend,
  type SelectorBackends,
} from "./routing";
import { withSelectorFallback } from "./selector_fallback";

const DEFAULT_LLM_SELECTOR_MODEL = "openai/gpt-5.6-luna";

// Effort for the degraded-mode LLM selector that covers GRPO policy outages.
// Low keeps the fallback decision latency close to the policy's own.
const FALLBACK_SELECTOR_REASONING_EFFORT = "low";

export function selectorBackendsFromEnvironment(
  env: Record<string, string | undefined>,
): SelectorBackends {
  const selectorModel = env.DARI_ROUTING_SELECTOR_MODEL ?? DEFAULT_LLM_SELECTOR_MODEL;
  const selectorApiKey = requiredEnvironmentValue(env, "DARI_ROUTING_SELECTOR_API_KEY");
  return {
    llm: createLlmSelectorBackend({
      model: selectorModel,
      apiKey: selectorApiKey,
    }),
    grpoPolicy: withSelectorFallback(
      createGrpoPolicySelectorBackend({
        endpoint: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_ENDPOINT"),
        bearerToken: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_TOKEN"),
        model: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_MODEL"),
        maxPromptTokens: optionalPositiveInteger(
          env,
          "DARI_ROUTING_GRPO_POLICY_MAX_PROMPT_TOKENS",
        ),
        timeoutMs: optionalPositiveInteger(env, "DARI_ROUTING_GRPO_POLICY_TIMEOUT_MS"),
      }),
      createLlmSelectorBackend({
        model: selectorModel,
        apiKey: selectorApiKey,
        reasoningEffort: FALLBACK_SELECTOR_REASONING_EFFORT,
      }),
    ),
  };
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

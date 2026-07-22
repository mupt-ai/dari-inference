import { HttpError } from "../http/errors";
import { createGrpoPolicySelectorBackend } from "./grpo_policy";
import {
  createLlmSelectorBackend,
  type SelectorBackends,
} from "./routing";

const DEFAULT_LLM_SELECTOR_MODEL = "openai/gpt-5.6-luna";

export function selectorBackendsFromEnvironment(
  env: Record<string, string | undefined>,
): SelectorBackends {
  return {
    llm: createLlmSelectorBackend({
      model: env.DARI_ROUTING_SELECTOR_MODEL ?? DEFAULT_LLM_SELECTOR_MODEL,
      apiKey: requiredEnvironmentValue(env, "DARI_ROUTING_SELECTOR_API_KEY"),
    }),
    grpoPolicy: createGrpoPolicySelectorBackend({
      endpoint: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_ENDPOINT"),
      bearerToken: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_TOKEN"),
      model: requiredEnvironmentValue(env, "DARI_ROUTING_GRPO_POLICY_MODEL"),
      maxPromptTokens: optionalPositiveInteger(
        env,
        "DARI_ROUTING_GRPO_POLICY_MAX_PROMPT_TOKENS",
      ),
      timeoutMs: optionalPositiveInteger(env, "DARI_ROUTING_GRPO_POLICY_TIMEOUT_MS"),
    }),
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

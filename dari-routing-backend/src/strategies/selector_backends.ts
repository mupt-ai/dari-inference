import { SELECTOR_LEASE_TURNS } from "@mupt-ai/dari-router/policy-engine";

import { HttpError } from "../http/errors";
import { createGrpoPolicySelectorBackend } from "./grpo_policy";
import { createJevPolicySelectorBackend } from "./jev_policy";
import {
  createLlmSelectorBackend,
  type SelectorBackend,
  type SelectorBackends,
} from "./routing";
import { withSelectorFallback } from "./selector_fallback";

const DEFAULT_LLM_SELECTOR_MODEL = "openai/gpt-5.6-luna";

// Effort for the degraded-mode LLM selector that covers Dari selector outages.
// Low keeps the fallback decision latency close to the policy's own.
const FALLBACK_SELECTOR_REASONING_EFFORT = "low";

export function selectorBackendsFromEnvironment(
  env: Record<string, string | undefined>,
): SelectorBackends {
  const selectorModel = env.DARI_ROUTING_SELECTOR_MODEL ?? DEFAULT_LLM_SELECTOR_MODEL;
  const selectorApiKey = requiredEnvironmentValue(env, "DARI_ROUTING_SELECTOR_API_KEY");
  const jevApiKey = env.DARI_ROUTING_JEV_API_KEY?.trim();
  const llmFallback = () =>
    createLlmSelectorBackend({
      model: selectorModel,
      apiKey: selectorApiKey,
      reasoningEffort: FALLBACK_SELECTOR_REASONING_EFFORT,
    });
  return {
    llm: createLlmSelectorBackend({
      model: selectorModel,
      apiKey: selectorApiKey,
    }),
    dari: withSelectorFallback(dariPolicyBackendFromEnvironment(env), llmFallback()),
    // A configured Jev backend can degrade on transient TypeSafe outages. A
    // missing key is a configuration error and must fail explicitly instead.
    jev: jevApiKey
      ? withSelectorFallback(
          createJevPolicySelectorBackend({ apiKey: jevApiKey }),
          llmFallback(),
        )
      : missingJevBackend(),
  };
}

// Advertise Jev's lease protocol even when unconfigured so continuation turns
// reach the configuration error instead of taking the generic stateless hold.
function missingJevBackend(): SelectorBackend {
  return {
    selectorModel: "unconfigured-jev-selector",
    negotiatedLeaseTurns: async () => SELECTOR_LEASE_TURNS,
    supportsSpeculativeRouting: false,
    contextWindowChars: async () => {
      throw new HttpError(
        500,
        "DARI_ROUTING_JEV_API_KEY is required for routers with the Jev selector.",
        "configuration_error",
      );
    },
    select: async () => {
      throw new HttpError(
        500,
        "DARI_ROUTING_JEV_API_KEY is required for routers with the Jev selector.",
        "configuration_error",
      );
    },
  };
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

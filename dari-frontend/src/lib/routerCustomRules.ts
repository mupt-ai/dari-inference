import type {
  Router,
  RouterCustomConfig,
  RouterRoleModels,
  RouterRolePrompts,
  RoutingStrategy,
} from "@/lib/auth";
import {
  thinkingLevelLabel,
  type ReasoningEffort,
} from "./reasoning";

export const CUSTOM_RULES_MAX_COUNT = 20;
const CUSTOM_RULE_WHEN_MAX_LENGTH = 500;
export type CustomThinkingLevel = ReasoningEffort | "auto";

export type CustomFormRule = {
  when: string;
  use: string;
  thinkingLevel: CustomThinkingLevel;
};

export type CustomFormState = { rules: CustomFormRule[] };

export function defaultCustomFormState(): CustomFormState {
  return { rules: [] };
}

export const NO_ROLE_MODELS: RouterRoleModels = { main: null, subagent: null };
export const NO_ROLE_PROMPTS: RouterRolePrompts = { main: null, subagent: null };
export const ROLE_PROMPT_MAX_LENGTH = 4000;

// Blank prompts are sent as null.
function trimmedRolePrompts(prompts: RouterRolePrompts): RouterRolePrompts {
  const trimmed = (prompt: string | null) => prompt?.trim() || null;
  return { main: trimmed(prompts.main), subagent: trimmed(prompts.subagent) };
}

// A router's rules apply only while it uses the custom strategy.
export function customFormStateFromRouter(
  router: Pick<Router, "routing_strategy" | "custom_config">,
): CustomFormState {
  const config =
    router.routing_strategy === "custom" ? router.custom_config : null;
  if (!config || config.rules.length === 0) return defaultCustomFormState();
  return {
    rules: config.rules.map((rule) => ({
      when: rule.when,
      use: rule.use,
      thinkingLevel: rule.thinking_level ?? "auto",
    })),
  };
}

export function thinkingLevelOptions(
  levels: readonly ReasoningEffort[] | undefined,
): Array<{ value: CustomThinkingLevel; label: string }> {
  return [
    { value: "auto", label: "Auto" },
    ...(levels ?? []).map((level) => ({
      value: level,
      label: thinkingLevelLabel(level),
    })),
  ];
}

export function validateCustomForm(
  state: CustomFormState,
  modelThinkingLevels: Readonly<Record<string, readonly ReasoningEffort[]>>,
): string | null {
  if (state.rules.length === 0) return null;
  if (state.rules.length > CUSTOM_RULES_MAX_COUNT) {
    return `A router supports at most ${CUSTOM_RULES_MAX_COUNT} instructions.`;
  }
  for (const rule of state.rules) {
    if (rule.when.trim() === "") {
      return "Every instruction needs a condition describing when it applies.";
    }
    if (rule.when.trim().length > CUSTOM_RULE_WHEN_MAX_LENGTH) {
      return `Instruction conditions are limited to ${CUSTOM_RULE_WHEN_MAX_LENGTH} characters.`;
    }
    const levels = modelThinkingLevels[rule.use.trim()];
    if (!levels) return "Every instruction needs one of the router's enabled models.";
    if (
      rule.thinkingLevel !== "auto" &&
      !levels.includes(rule.thinkingLevel)
    ) {
      return "Every pinned instruction thinking level must be enabled for its model.";
    }
  }
  return null;
}

function buildCustomConfig(state: CustomFormState): RouterCustomConfig {
  return {
    rules: state.rules.map((rule) => ({
      when: rule.when.trim(),
      use: rule.use.trim(),
      thinking_level:
        rule.thinkingLevel === "auto" ? null : rule.thinkingLevel,
    })),
  };
}

// Roles pinned to a model the router no longer enables fall back to routing.
export function enabledRoleModels(
  roleModels: RouterRoleModels,
  models: readonly string[],
): RouterRoleModels {
  const enabled = (model: string | null) =>
    model !== null && models.includes(model) ? model : null;
  return { main: enabled(roleModels.main), subagent: enabled(roleModels.subagent) };
}

export type RouterRoutingPayload = {
  routing_strategy: RoutingStrategy;
  custom_config?: RouterCustomConfig;
  role_models: RouterRoleModels;
  role_prompts: RouterRolePrompts;
};

// Routing instructions make a router custom; without any, Dari routes on evals.
// Instructions only steer: a request none matches routes among every model.
// Returns null while the instructions are invalid.
export function routerRoutingPayload(
  state: CustomFormState,
  roleModels: RouterRoleModels,
  rolePrompts: RouterRolePrompts,
  modelThinkingLevels: Readonly<Record<string, readonly ReasoningEffort[]>>,
): RouterRoutingPayload | null {
  if (validateCustomForm(state, modelThinkingLevels) !== null) return null;
  const role_prompts = trimmedRolePrompts(rolePrompts);
  if (
    (role_prompts.main?.length ?? 0) > ROLE_PROMPT_MAX_LENGTH ||
    (role_prompts.subagent?.length ?? 0) > ROLE_PROMPT_MAX_LENGTH
  ) {
    return null;
  }
  const role_models = enabledRoleModels(
    roleModels,
    Object.keys(modelThinkingLevels),
  );
  if (state.rules.length === 0) {
    return { routing_strategy: "dari", role_models, role_prompts };
  }
  return {
    routing_strategy: "custom",
    custom_config: buildCustomConfig(state),
    role_models,
    role_prompts,
  };
}

export function customConfigsEqual(
  left: RouterCustomConfig | null,
  right: RouterCustomConfig | null,
): boolean {
  if (left === null || right === null) return left === right;
  return (
    left.rules.length === right.rules.length &&
    left.rules.every(
      (rule, index) =>
        rule.when === right.rules[index].when &&
        rule.use === right.rules[index].use &&
        (rule.thinking_level ?? null) ===
          (right.rules[index].thinking_level ?? null),
    )
  );
}

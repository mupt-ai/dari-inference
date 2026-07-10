import type { RouterCustomConfig, RouterCustomRule } from "@/lib/auth";

export const CUSTOM_RULES_MAX_COUNT = 20;
export const CUSTOM_RULE_WHEN_MAX_LENGTH = 500;

export type CustomFormState = {
  rules: RouterCustomRule[];
  // "" means no default model.
  defaultModel: string;
};

export function defaultCustomFormState(): CustomFormState {
  return { rules: [{ when: "", use: "" }], defaultModel: "" };
}

export function customFormStateFromConfig(
  config: RouterCustomConfig | null
): CustomFormState {
  if (!config || config.rules.length === 0) return defaultCustomFormState();
  return {
    rules: config.rules.map((rule) => ({ when: rule.when, use: rule.use })),
    defaultModel: config.default ?? "",
  };
}

export function validateCustomForm(
  state: CustomFormState,
  models: string[]
): string | null {
  if (state.rules.length === 0) {
    return "Add at least one routing rule.";
  }
  if (state.rules.length > CUSTOM_RULES_MAX_COUNT) {
    return `A router supports at most ${CUSTOM_RULES_MAX_COUNT} rules.`;
  }
  const enabled = new Set(models);
  for (const rule of state.rules) {
    if (rule.when.trim() === "") {
      return "Every rule needs a condition describing when it applies.";
    }
    if (rule.when.trim().length > CUSTOM_RULE_WHEN_MAX_LENGTH) {
      return `Rule conditions are limited to ${CUSTOM_RULE_WHEN_MAX_LENGTH} characters.`;
    }
    if (!enabled.has(rule.use.trim())) {
      return "Every rule needs one of the router's enabled models.";
    }
  }
  const defaultModel = state.defaultModel.trim();
  if (defaultModel !== "" && !enabled.has(defaultModel)) {
    return "The default model must be one of the router's enabled models.";
  }
  return null;
}

export function buildCustomConfig(
  state: CustomFormState,
  models: string[]
): RouterCustomConfig | null {
  if (validateCustomForm(state, models) !== null) return null;
  return {
    rules: state.rules.map((rule) => ({ when: rule.when.trim(), use: rule.use.trim() })),
    default: state.defaultModel.trim() === "" ? null : state.defaultModel.trim(),
  };
}

export function customConfigsEqual(
  left: RouterCustomConfig | null,
  right: RouterCustomConfig | null
): boolean {
  if (left === null || right === null) return left === right;
  return (
    (left.default ?? null) === (right.default ?? null) &&
    left.rules.length === right.rules.length &&
    left.rules.every(
      (rule, index) =>
        rule.when === right.rules[index].when && rule.use === right.rules[index].use
    )
  );
}

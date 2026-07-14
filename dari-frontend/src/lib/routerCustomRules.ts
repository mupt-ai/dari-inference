import type { RouterCustomConfig } from "@/lib/auth";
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

export type CustomFormState = {
  rules: CustomFormRule[];
  defaultModel: string;
  defaultThinkingLevel: CustomThinkingLevel;
};

export function defaultCustomFormState(): CustomFormState {
  return {
    rules: [{ when: "", use: "", thinkingLevel: "auto" }],
    defaultModel: "",
    defaultThinkingLevel: "auto",
  };
}

export function customFormStateFromConfig(
  config: RouterCustomConfig | null,
): CustomFormState {
  if (!config || config.rules.length === 0) return defaultCustomFormState();
  return {
    rules: config.rules.map((rule) => ({
      when: rule.when,
      use: rule.use,
      thinkingLevel: rule.thinking_level ?? "auto",
    })),
    defaultModel: config.default ?? "",
    defaultThinkingLevel: config.default_thinking_level ?? "auto",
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
  if (state.rules.length === 0) return "Add at least one routing rule.";
  if (state.rules.length > CUSTOM_RULES_MAX_COUNT) {
    return `A router supports at most ${CUSTOM_RULES_MAX_COUNT} rules.`;
  }
  for (const rule of state.rules) {
    if (rule.when.trim() === "") {
      return "Every rule needs a condition describing when it applies.";
    }
    if (rule.when.trim().length > CUSTOM_RULE_WHEN_MAX_LENGTH) {
      return `Rule conditions are limited to ${CUSTOM_RULE_WHEN_MAX_LENGTH} characters.`;
    }
    const levels = modelThinkingLevels[rule.use.trim()];
    if (!levels) return "Every rule needs one of the router's enabled models.";
    if (
      rule.thinkingLevel !== "auto" &&
      !levels.includes(rule.thinkingLevel)
    ) {
      return "Every pinned rule thinking level must be enabled for its model.";
    }
  }
  const defaultModel = state.defaultModel.trim();
  if (defaultModel === "") return null;
  const defaultLevels = modelThinkingLevels[defaultModel];
  if (!defaultLevels) {
    return "The fallback model must be one of the router's enabled models.";
  }
  if (
    state.defaultThinkingLevel !== "auto" &&
    !defaultLevels.includes(state.defaultThinkingLevel)
  ) {
    return "The pinned fallback thinking level must be enabled for its model.";
  }
  return null;
}

export function buildCustomConfig(
  state: CustomFormState,
  modelThinkingLevels: Readonly<Record<string, readonly ReasoningEffort[]>>,
): RouterCustomConfig | null {
  if (validateCustomForm(state, modelThinkingLevels) !== null) return null;
  const defaultModel = state.defaultModel.trim();
  return {
    rules: state.rules.map((rule) => ({
      when: rule.when.trim(),
      use: rule.use.trim(),
      thinking_level:
        rule.thinkingLevel === "auto" ? null : rule.thinkingLevel,
    })),
    default: defaultModel === "" ? null : defaultModel,
    default_thinking_level:
      defaultModel === "" || state.defaultThinkingLevel === "auto"
        ? null
        : state.defaultThinkingLevel,
  };
}

export function customConfigsEqual(
  left: RouterCustomConfig | null,
  right: RouterCustomConfig | null,
): boolean {
  if (left === null || right === null) return left === right;
  return (
    (left.default ?? null) === (right.default ?? null) &&
    (left.default_thinking_level ?? null) ===
      (right.default_thinking_level ?? null) &&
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

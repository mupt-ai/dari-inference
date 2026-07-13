export const REASONING_EFFORTS = [
  "off",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
] as const;

export type ReasoningEffort = (typeof REASONING_EFFORTS)[number];

const THINKING_LEVEL_COPY: Record<
  ReasoningEffort,
  {
    label: string;
    description: string;
  }
> = {
  off: {
    label: "Off",
    description: "Use a non-reasoning mode when the model supports one.",
  },
  minimal: { label: "Minimal", description: "Smallest reasoning budget." },
  low: { label: "Low", description: "Lower reasoning budget." },
  medium: { label: "Medium", description: "Balanced reasoning budget." },
  high: { label: "High", description: "Higher reasoning budget." },
  xhigh: { label: "Extra High", description: "Very high reasoning budget." },
  max: { label: "Max", description: "Maximum reasoning budget." },
};

export const THINKING_LEVEL_OPTIONS = REASONING_EFFORTS.map((value) => ({
  value,
  ...THINKING_LEVEL_COPY[value],
}));

export function isReasoningEffort(value: string): value is ReasoningEffort {
  return REASONING_EFFORTS.some((effort) => effort === value);
}

export function thinkingLevelLabel(level: ReasoningEffort): string {
  return THINKING_LEVEL_COPY[level].label;
}

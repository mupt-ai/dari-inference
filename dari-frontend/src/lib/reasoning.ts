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
  minimal: {
    label: "Minimal",
    description: "Use the model's smallest available thinking effort.",
  },
  low: { label: "Low", description: "Use a lower thinking effort." },
  medium: {
    label: "Medium",
    description: "Balance capability, latency, and cost.",
  },
  high: { label: "High", description: "Use a higher thinking effort." },
  xhigh: {
    label: "Extra High",
    description: "Use an extended thinking effort.",
  },
  max: {
    label: "Max",
    description: "Use the model's maximum thinking effort.",
  },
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

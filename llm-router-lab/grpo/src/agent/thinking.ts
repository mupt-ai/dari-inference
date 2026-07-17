import { DEFAULT_SANDBOX_THINKING_LEVEL } from "./defaults.js";

export { DEFAULT_SANDBOX_THINKING_LEVEL } from "./defaults.js";

export const SANDBOX_THINKING_LEVELS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;

export type SandboxThinkingLevel = (typeof SANDBOX_THINKING_LEVELS)[number];

export function normalizeSandboxThinkingLevel(value: string | undefined): SandboxThinkingLevel {
  const normalized = value?.trim().toLowerCase() ?? DEFAULT_SANDBOX_THINKING_LEVEL;
  if (isSandboxThinkingLevel(normalized)) return normalized;
  throw new Error(`Invalid thinking level ${value}. Expected one of: ${SANDBOX_THINKING_LEVELS.join(", ")}`);
}

export function isSandboxThinkingLevel(value: string): value is SandboxThinkingLevel {
  return (SANDBOX_THINKING_LEVELS as readonly string[]).includes(value);
}

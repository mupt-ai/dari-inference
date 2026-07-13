import type { ReasoningEffort } from "../types";

export const FIXED_TURN_COST_PROJECTED_TURNS = 10;

export const FIXED_TURN_OUTPUT_TOKENS_BY_REASONING: Record<ReasoningEffort, number> = {
  off: 1200,
  minimal: 1400,
  low: 1800,
  medium: 2500,
  high: 4000,
  xhigh: 6500,
  max: 10_000,
};

export const FIXED_TURN_CACHE_HIT_PROBABILITY = {
  openai: 0.95,
  anthropic: 0.99,
  fireworks: 0.88,
} as const;

type FixedTurnCacheProvider = keyof typeof FIXED_TURN_CACHE_HIT_PROBABILITY;

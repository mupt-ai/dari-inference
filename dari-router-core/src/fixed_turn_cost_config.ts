export const FIXED_TURN_COST_PROJECTED_TURNS = 10;

export const FIXED_TURN_CACHE_HIT_PROBABILITY = {
  openai: 0.95,
  anthropic: 0.99,
  fireworks: 0.88,
  // 48/50 follow-up requests hit in the July 2026 25-agent Pi benchmark.
  // First turns are excluded because fixed-turn turn one uses live warmth.
  meta: 0.96,
} as const;

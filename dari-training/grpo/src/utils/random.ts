import seedrandom from "seedrandom";

export type Rng = () => number;

// Deterministic PRNG so seeded permutations are reproducible.
export function createRng(seed: number): Rng {
  return seedrandom(String(seed));
}

// One draw from N(mean, stdev), clamped to ±2.5 stdev so a single unlucky
// draw cannot run away.
export function clampedNormal(mean: number, stdev: number, rng: Rng): number {
  const draw = Math.sqrt(-2 * Math.log(1 - rng())) * Math.cos(2 * Math.PI * rng());
  return mean + stdev * Math.max(-2.5, Math.min(2.5, draw));
}

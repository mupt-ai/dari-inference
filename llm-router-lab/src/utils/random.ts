import seedrandom from "seedrandom";
import { randomNormal } from "d3-random";
import { shuffler } from "d3-array";

export type Rng = () => number;

// Deterministic PRNG so seeded exports are reproducible.
export function createRng(seed: number): Rng {
  return seedrandom(String(seed));
}

// Fisher-Yates shuffled copy; the input is left untouched.
export function shuffled<T>(items: readonly T[], rng: Rng): T[] {
  return shuffler(rng)([...items]);
}

export function sampleWithoutReplacement<T>(items: readonly T[], count: number, rng: Rng): T[] {
  return shuffled(items, rng).slice(0, Math.min(count, items.length));
}

// One draw from N(mean, stdev), clamped to ±2.5 stdev so a single unlucky
// draw cannot run away.
export function clampedNormal(mean: number, stdev: number, rng: Rng): number {
  const draw = randomNormal.source(rng)(mean, stdev)();
  return Math.min(mean + 2.5 * stdev, Math.max(mean - 2.5 * stdev, draw));
}

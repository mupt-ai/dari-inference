// The benchmark evidence the router policy sees: a hand-written file of raw
// leaderboard scores. Scores are never normalized; every eval in the file is
// shown on every decision on its own scale, optionally with per-group noise.
import { REASONING_EFFORTS, type ReasoningEffort } from "@mupt-ai/dari-router/policy-engine";

import type { JsonObject } from "./types.js";
import { clampedNormal, createRng } from "./utils/random.js";

// One eval as written in an evals file. Scores are keyed by
// "<provider>/<model>" (applies at every reasoning effort) or
// "<provider>/<model>:<reasoning effort>" (that effort only). Optional costs
// use the same keys: model API USD for one task of the benchmark.
export interface EvalFileEntry {
  name: string;
  description: string;
  min: number;
  max: number;
  scores: Record<string, number>;
  costs?: Record<string, number>;
}

// The router's RouterEval shape, which production routing turns into the
// policy's benchmark section.
export interface RouterEvalCard extends JsonObject {
  id: string;
  name: string;
  description: string;
  min_score: number;
  max_score: number;
  scores: Array<{
    model_id: string;
    score: number;
    thinking_level: ReasoningEffort | null;
    cost_per_task_usd?: number;
  }>;
}

export function parseEvalsFile(value: unknown): RouterEvalCard[] {
  if (!Array.isArray(value) || value.length === 0) {
    throw new Error("An evals file must be a non-empty JSON array");
  }
  const cards = value.map((entry, index) => evalCard(entry, index));
  const ids = new Set<string>();
  for (const card of cards) {
    if (ids.has(card.id)) throw new Error(`Duplicate eval name ${card.name}`);
    ids.add(card.id);
  }
  return cards;
}

/**
 * Seeded per-group noise: each score moves by N(0, noise × scale range),
 * clamped to ±2.5σ and to the eval's bounds, so the policy cannot memorize
 * exact values across groups. noise 0 returns the evals unchanged.
 */
export function withEvalNoise(
  cards: readonly RouterEvalCard[],
  noise: number,
  seed: number,
): RouterEvalCard[] {
  if (noise === 0) return [...cards];
  const rng = createRng(seed);
  return cards.map((card) => ({
    ...card,
    scores: card.scores.map((score) => ({
      ...score,
      score: Math.min(
        card.max_score,
        Math.max(
          card.min_score,
          clampedNormal(score.score, noise * (card.max_score - card.min_score), rng),
        ),
      ),
    })),
  }));
}

function evalCard(value: unknown, index: number): RouterEvalCard {
  const label = `evals[${index}]`;
  const entry = record(value, label);
  const name = nonEmptyString(entry["name"], `${label}.name`);
  const description = nonEmptyString(entry["description"], `${label}.description`);
  const min = finiteNumber(entry["min"], `${label}.min`);
  const max = finiteNumber(entry["max"], `${label}.max`);
  if (min >= max) throw new Error(`${label} needs min < max`);
  const scores = Object.entries(record(entry["scores"], `${label}.scores`)).map(
    ([key, raw]) => {
      const score = finiteNumber(raw, `${label}.scores.${key}`);
      if (score < min || score > max) {
        throw new Error(`${label}.scores.${key} is outside ${min}–${max}`);
      }
      const [modelId, thinkingLevel] = scoreKey(key, `${label}.scores`);
      return { model_id: modelId, score, thinking_level: thinkingLevel, key };
    },
  );
  if (scores.length === 0) throw new Error(`${label}.scores must not be empty`);
  const costs = entry["costs"] === undefined ? {} : record(entry["costs"], `${label}.costs`);
  for (const [key, raw] of Object.entries(costs)) {
    const cost = finiteNumber(raw, `${label}.costs.${key}`);
    if (cost <= 0) throw new Error(`${label}.costs.${key} must be positive`);
    if (!(key in record(entry["scores"], `${label}.scores`))) {
      throw new Error(`${label}.costs.${key} has no score`);
    }
  }
  return {
    id: evalIdForName(name),
    name,
    description,
    min_score: min,
    max_score: max,
    scores: scores.map(({ key, ...score }) =>
      typeof costs[key] === "number" ? { ...score, cost_per_task_usd: costs[key] } : score,
    ),
  };
}

/** An eval's id is its name's slug, so names that differ only in punctuation collide. */
export function evalIdForName(name: string): string {
  return `eval_${name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")}`;
}

function scoreKey(key: string, label: string): [string, ReasoningEffort | null] {
  const colon = key.lastIndexOf(":");
  const modelId = colon === -1 ? key : key.slice(0, colon);
  if (!/^[^/\s]+\/\S+$/.test(modelId)) {
    throw new Error(`${label} key ${key} must be <provider>/<model>[:<reasoning effort>]`);
  }
  if (colon === -1) return [modelId, null];
  const effort = key.slice(colon + 1);
  if (!REASONING_EFFORTS.includes(effort as ReasoningEffort)) {
    throw new Error(`${label} key ${key} has unknown reasoning effort ${effort}`);
  }
  return [modelId, effort as ReasoningEffort];
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}

function nonEmptyString(value: unknown, label: string): string {
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new Error(`${label} must be a non-empty string`);
  }
  return value.trim();
}

function finiteNumber(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`${label} must be a finite number`);
  }
  return value;
}

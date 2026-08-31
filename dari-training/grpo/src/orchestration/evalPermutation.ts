import { createHash } from "node:crypto";

import {
  jsonRecord,
  REASONING_EFFORTS,
  requiredString,
  type ReasoningEffort,
} from "@mupt-ai/dari-router/policy-engine";

import type { JsonObject } from "../types.js";
import {
  clampedNormal,
  createRng,
  sampleWithoutReplacement,
  shuffled,
} from "../utils/random.js";

export const MIN_EVAL_CARDS_PER_GROUP = 5;
export const MAX_EVAL_CARDS_PER_GROUP = 10;
export const DEFAULT_SYNTHETIC_JITTER_FRACTION = 0.01;

export interface PublicEvalCatalogScore extends JsonObject {
  model_id: string;
  score: number;
  notes: string | null;
  thinking_level: ReasoningEffort | null;
  source_row_name: string | null;
  source_date: string | null;
  last_synced_at: string | null;
  sample_count: number | null;
}

export interface PublicEvalCatalogCard extends JsonObject {
  id: string;
  name: string;
  description: string;
  min_score: number;
  max_score: number;
  source_id: string;
  source_name: string;
  source_url: string;
  harness: string;
  updated_at: string | null;
  scores: PublicEvalCatalogScore[];
}

export interface GrpoEvalCatalogSnapshot extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_public_eval_catalog_snapshot";
  routerId: string;
  capturedAt: string;
  cards: PublicEvalCatalogCard[];
}

export interface GrpoEvalJitter extends JsonObject {
  raw_score: number;
  scale: number;
  scale_kind: "binomial_standard_error" | "synthetic_range_fraction";
}

export interface GrpoPermutedEvalScore extends PublicEvalCatalogScore {
  jitter: GrpoEvalJitter;
}

export interface GrpoPermutedEvalCard extends PublicEvalCatalogCard {
  scores: GrpoPermutedEvalScore[];
}

export interface GrpoEvalPermutation extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_eval_permutation";
  seed: number;
  seeds: {
    count: number;
    sample: number;
    order: number;
    jitter: number;
  };
  minCardCount: number;
  maxCardCount: number;
  evals: GrpoPermutedEvalCard[];
}

/**
 * Stratified draw: every group's card set mixes task-relevant evals with
 * deliberate distractors, so the policy learns to weigh on-domain evidence
 * and ignore off-domain cards rather than treating any score as signal.
 */
export interface GrpoEvalStrata {
  relevantIds: readonly string[];
  distractorIds: readonly string[];
  // Inclusive [min, max] cards drawn per stratum.
  relevantRange: readonly [number, number];
  distractorRange: readonly [number, number];
}

export function createEvalCatalogSnapshot(args: {
  routerId: string;
  capturedAt: string;
  catalog: readonly JsonObject[];
}): GrpoEvalCatalogSnapshot {
  const cards = args.catalog.map((value, index) => parseCatalogCard(value, index));
  const ids = new Set<string>();
  for (const card of cards) {
    if (ids.has(card.id)) throw new Error(`Duplicate public eval catalog id ${card.id}`);
    ids.add(card.id);
  }
  return {
    schemaVersion: 1,
    kind: "grpo_public_eval_catalog_snapshot",
    routerId: args.routerId,
    capturedAt: args.capturedAt,
    cards,
  };
}

export function createEvalPermutation(args: {
  snapshot: GrpoEvalCatalogSnapshot;
  seed: number;
  minCardCount?: number;
  maxCardCount?: number;
  syntheticJitterFraction?: number;
  strata?: GrpoEvalStrata;
}): GrpoEvalPermutation {
  const syntheticJitterFraction =
    args.syntheticJitterFraction ?? DEFAULT_SYNTHETIC_JITTER_FRACTION;
  if (!Number.isFinite(syntheticJitterFraction) || syntheticJitterFraction < 0) {
    throw new Error("syntheticJitterFraction must be a finite non-negative number");
  }

  const usableCards = args.snapshot.cards.filter(isUsableEvalCatalogCard);

  const seeds = {
    count: deriveSeed(args.seed, "count"),
    sample: deriveSeed(args.seed, "sample"),
    order: deriveSeed(args.seed, "order"),
    jitter: deriveSeed(args.seed, "jitter"),
  };

  let minCardCount: number;
  let maxCardCount: number;
  let sampled: PublicEvalCatalogCard[];
  if (args.strata !== undefined) {
    const strata = validatedStrata(args.strata);
    minCardCount = strata.relevantRange[0] + strata.distractorRange[0];
    maxCardCount = strata.relevantRange[1] + strata.distractorRange[1];
    sampled = [
      ...sampleStratum(usableCards, strata.relevantIds, strata.relevantRange, seeds.count, seeds.sample, "relevant"),
      ...sampleStratum(usableCards, strata.distractorIds, strata.distractorRange, deriveSeed(seeds.count, "distractor"), deriveSeed(seeds.sample, "distractor"), "distractor"),
    ];
  } else {
    minCardCount = args.minCardCount ?? MIN_EVAL_CARDS_PER_GROUP;
    maxCardCount = args.maxCardCount ?? MAX_EVAL_CARDS_PER_GROUP;
    validateCardCountRange(minCardCount, maxCardCount);
    if (usableCards.length < minCardCount) {
      throw new Error(
        `GRPO requires at least ${minCardCount} usable public eval cards, got ${usableCards.length}`,
      );
    }
    const availableMaximum = Math.min(maxCardCount, usableCards.length);
    const countRng = createRng(seeds.count);
    const cardCount =
      minCardCount + Math.floor(countRng() * (availableMaximum - minCardCount + 1));
    sampled = sampleWithoutReplacement(
      usableCards,
      cardCount,
      createRng(seeds.sample),
    );
  }
  const ordered = shuffled(sampled, createRng(seeds.order));
  const jitterRng = createRng(seeds.jitter);
  const evals = ordered.map((card) =>
    jitterCard(card, jitterRng, syntheticJitterFraction),
  );

  return {
    schemaVersion: 1,
    kind: "grpo_eval_permutation",
    seed: args.seed,
    seeds,
    minCardCount,
    maxCardCount,
    evals,
  };
}

function jitterCard(
  card: PublicEvalCatalogCard,
  rng: () => number,
  syntheticJitterFraction: number,
): GrpoPermutedEvalCard {
  const range = card.max_score - card.min_score;
  return {
    ...card,
    scores: card.scores.map((score) => {
      const normalized = (score.score - card.min_score) / range;
      const scale =
        score.sample_count === null
          ? range * syntheticJitterFraction
          : range *
            Math.sqrt((normalized * (1 - normalized)) / score.sample_count);
      const jittered = Math.min(
        card.max_score,
        Math.max(card.min_score, clampedNormal(score.score, scale, rng)),
      );
      return {
        ...score,
        score: jittered,
        jitter: {
          raw_score: score.score,
          scale,
          scale_kind:
            score.sample_count === null
              ? "synthetic_range_fraction"
              : "binomial_standard_error",
        },
      };
    }),
  };
}

function parseCatalogCard(value: JsonObject, index: number): PublicEvalCatalogCard {
  const label = `public eval catalog[${index}]`;
  const minScore = finiteNumber(value["min_score"], `${label}.min_score`);
  const maxScore = finiteNumber(value["max_score"], `${label}.max_score`);
  if (minScore >= maxScore) throw new Error(`${label} score range is invalid`);
  const scoresRaw = value["scores"];
  if (!Array.isArray(scoresRaw)) throw new Error(`${label}.scores must be an array`);
  const scores = scoresRaw.map((score, scoreIndex) =>
    parseCatalogScore(score, `${label}.scores[${scoreIndex}]`, minScore, maxScore),
  );
  const scoreKeys = new Set<string>();
  for (const score of scores) {
    const key = `${score.model_id}\u0000${score.thinking_level ?? ""}`;
    if (scoreKeys.has(key)) throw new Error(`${label} has duplicate score mapping ${key}`);
    scoreKeys.add(key);
  }
  return {
    id: requiredString(value["id"], `${label}.id`),
    name: requiredString(value["name"], `${label}.name`),
    description: requiredString(value["description"], `${label}.description`),
    min_score: minScore,
    max_score: maxScore,
    source_id: requiredString(value["source_id"], `${label}.source_id`),
    source_name: requiredString(value["source_name"], `${label}.source_name`),
    source_url: requiredString(value["source_url"], `${label}.source_url`),
    harness: requiredString(value["harness"], `${label}.harness`),
    updated_at: optionalString(value["updated_at"], `${label}.updated_at`),
    scores,
  };
}

function parseCatalogScore(
  value: unknown,
  label: string,
  minScore: number,
  maxScore: number,
): PublicEvalCatalogScore {
  const record = jsonRecord(value, label);
  const score = finiteNumber(record["score"], `${label}.score`);
  if (score < minScore || score > maxScore) {
    throw new Error(`${label}.score must be between ${minScore} and ${maxScore}`);
  }
  const sampleCountValue = record["sample_count"];
  const sampleCount =
    sampleCountValue === null || sampleCountValue === undefined
      ? null
      : positiveInteger(sampleCountValue, `${label}.sample_count`);
  const thinkingLevel = optionalString(
    record["thinking_level"],
    `${label}.thinking_level`,
  );
  if (
    thinkingLevel !== null &&
    !REASONING_EFFORTS.includes(thinkingLevel as ReasoningEffort)
  ) {
    throw new Error(
      `${label}.thinking_level must be one of ${REASONING_EFFORTS.join(", ")}`,
    );
  }
  return {
    model_id: requiredString(record["model_id"], `${label}.model_id`),
    score,
    notes: optionalString(record["notes"], `${label}.notes`),
    thinking_level: thinkingLevel as ReasoningEffort | null,
    source_row_name: optionalString(
      record["source_row_name"],
      `${label}.source_row_name`,
    ),
    source_date: optionalString(record["source_date"], `${label}.source_date`),
    last_synced_at: optionalString(
      record["last_synced_at"],
      `${label}.last_synced_at`,
    ),
    sample_count: sampleCount,
  };
}

export function isUsableEvalCatalogCard(card: PublicEvalCatalogCard): boolean {
  return card.updated_at !== null && card.scores.length > 0;
}

function validatedStrata(strata: GrpoEvalStrata): GrpoEvalStrata {
  const relevant = new Set(strata.relevantIds);
  const distractors = new Set(strata.distractorIds);
  if (relevant.size !== strata.relevantIds.length || distractors.size !== strata.distractorIds.length) {
    throw new Error("Eval strata ids must be unique within each stratum");
  }
  for (const id of distractors) {
    if (relevant.has(id)) throw new Error(`Eval ${id} cannot be both relevant and a distractor`);
  }
  for (const [label, [minimum, maximum]] of [
    ["relevant", strata.relevantRange],
    ["distractor", strata.distractorRange],
  ] as const) {
    if (!Number.isInteger(minimum) || !Number.isInteger(maximum) || minimum < 1 || minimum > maximum) {
      throw new Error(`Eval strata ${label} range must be integers with 1 <= min <= max`);
    }
  }
  return strata;
}

function sampleStratum(
  usableCards: PublicEvalCatalogCard[],
  ids: readonly string[],
  range: readonly [number, number],
  countSeed: number,
  sampleSeed: number,
  label: string,
): PublicEvalCatalogCard[] {
  const wanted = new Set(ids);
  const cards = usableCards.filter((card) => wanted.has(card.id));
  if (cards.length < range[0]) {
    throw new Error(
      `GRPO requires at least ${range[0]} usable ${label} eval cards, got ${cards.length}`,
    );
  }
  const maximum = Math.min(range[1], cards.length);
  const count = range[0] + Math.floor(createRng(countSeed)() * (maximum - range[0] + 1));
  return sampleWithoutReplacement(cards, count, createRng(sampleSeed));
}

function validateCardCountRange(minimum: number, maximum: number): void {
  if (!Number.isInteger(minimum) || !Number.isInteger(maximum)) {
    throw new Error("Eval card count bounds must be integers");
  }
  if (minimum < MIN_EVAL_CARDS_PER_GROUP || maximum > MAX_EVAL_CARDS_PER_GROUP) {
    throw new Error(
      `Eval card count bounds must stay within ${MIN_EVAL_CARDS_PER_GROUP}–${MAX_EVAL_CARDS_PER_GROUP}`,
    );
  }
  if (minimum > maximum) throw new Error("Minimum eval card count exceeds maximum");
}

function deriveSeed(seed: number, label: string): number {
  if (!Number.isSafeInteger(seed)) throw new Error("GRPO eval seed must be a safe integer");
  const digest = createHash("sha256").update(`${seed}\u0000${label}`).digest();
  return digest.readUInt32BE(0);
}

function optionalString(value: unknown, label: string): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string") throw new Error(`${label} must be a string or null`);
  return value;
}

function finiteNumber(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`${label} must be a finite number`);
  }
  return value;
}

function positiveInteger(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value <= 0) {
    throw new Error(`${label} must be a positive integer`);
  }
  return value;
}

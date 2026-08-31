import { describe, expect, it } from "vitest";

import type { JsonObject } from "../types.js";
import {
  createEvalCatalogSnapshot,
  createEvalPermutation,
  isUsableEvalCatalogCard,
} from "./evalPermutation.js";

function catalogCard(
  index: number,
  options: {
    updatedAt?: string | null;
    scores?: number;
    sampleCount?: number | null;
  } = {},
): JsonObject {
  const scoreCount = options.scores ?? 2;
  return {
    id: `evl_public_${String(index).padStart(2, "0")}`,
    name: `Benchmark ${index}`,
    description: `Description for benchmark ${index}.`,
    min_score: 0,
    max_score: 100,
    source_id: "test_source",
    source_name: "Test Source",
    source_url: `https://example.test/${index}`,
    harness: `Harness ${index}`,
    updated_at:
      options.updatedAt === undefined
        ? "2026-07-14T00:00:00Z"
        : options.updatedAt,
    scores: Array.from({ length: scoreCount }, (_, scoreIndex) => ({
      model_id: `provider/model-${scoreIndex}`,
      score: 30 + (index % 60) + scoreIndex,
      notes: `Upstream row ${scoreIndex}`,
      thinking_level: scoreIndex === 0 ? "off" : "high",
      source_row_name: `Source Model ${scoreIndex}`,
      source_date: "2026-07-01",
      last_synced_at: "2026-07-14T00:00:00Z",
      sample_count: options.sampleCount ?? null,
    })),
  };
}

function snapshot(cardCount = 33) {
  return createEvalCatalogSnapshot({
    routerId: "rtr_training",
    capturedAt: "2026-07-14T00:00:00Z",
    catalog: Array.from({ length: cardCount }, (_, index) => catalogCard(index)),
  });
}

describe("GRPO public eval catalog snapshots", () => {
  it("preserves the complete catalog, descriptions, mappings, and usability", () => {
    const result = createEvalCatalogSnapshot({
      routerId: "rtr_training",
      capturedAt: "2026-07-14T00:00:00Z",
      catalog: [
        catalogCard(0),
        catalogCard(1, { updatedAt: null, scores: 0 }),
        catalogCard(2, { scores: 0 }),
      ],
    });

    expect(result).toMatchObject({
      kind: "grpo_public_eval_catalog_snapshot",
      routerId: "rtr_training",
    });
    expect(result.cards).toHaveLength(3);
    expect(result).not.toHaveProperty("totalCardCount");
    expect(result).not.toHaveProperty("usableCardCount");
    expect(result.cards.filter(isUsableEvalCatalogCard)).toHaveLength(1);
    expect(result.cards[0]).not.toHaveProperty("source_kind");
    expect(result.cards[0]).not.toHaveProperty("synced");
    expect(result.cards[0]).toMatchObject({
      description: "Description for benchmark 0.",
      scores: [
        expect.objectContaining({
          model_id: "provider/model-0",
          thinking_level: "off",
          source_row_name: "Source Model 0",
        }),
        expect.any(Object),
      ],
    });
  });

  it("rejects duplicate card IDs and duplicate model/reasoning mappings", () => {
    expect(() =>
      createEvalCatalogSnapshot({
        routerId: "rtr_training",
        capturedAt: "2026-07-14T00:00:00Z",
        catalog: [catalogCard(0), catalogCard(0)],
      }),
    ).toThrow("Duplicate public eval catalog id");

    const duplicateScores = catalogCard(1);
    duplicateScores["scores"] = [
      {
        model_id: "provider/model",
        thinking_level: "high",
        score: 50,
        notes: null,
        source_row_name: null,
        source_date: null,
        last_synced_at: null,
        sample_count: null,
      },
      {
        model_id: "provider/model",
        thinking_level: "high",
        score: 55,
        notes: null,
        source_row_name: null,
        source_date: null,
        last_synced_at: null,
        sample_count: null,
      },
    ];
    expect(() =>
      createEvalCatalogSnapshot({
        routerId: "rtr_training",
        capturedAt: "2026-07-14T00:00:00Z",
        catalog: [duplicateScores],
      }),
    ).toThrow("duplicate score mapping");
  });

  it("rejects malformed card metadata and score rows", () => {
    const expectInvalid = (card: JsonObject, message: string) => {
      expect(() =>
        createEvalCatalogSnapshot({
          routerId: "rtr_training",
          capturedAt: "2026-07-14T00:00:00Z",
          catalog: [card],
        }),
      ).toThrow(message);
    };

    expectInvalid({ ...catalogCard(0), id: "" }, "id must be a non-empty string");
    expectInvalid({ ...catalogCard(0), min_score: Number.NaN }, "min_score must be a finite number");
    expectInvalid({ ...catalogCard(0), min_score: 100 }, "score range is invalid");
    expectInvalid({ ...catalogCard(0), updated_at: 7 }, "updated_at must be a string or null");
    expectInvalid({ ...catalogCard(0), scores: [null] }, "scores[0] must be an object");

    const invalidScore = (changes: JsonObject): JsonObject => ({
      ...catalogCard(0),
      scores: [
        {
          model_id: "provider/model",
          thinking_level: null,
          score: 50,
          notes: null,
          source_row_name: null,
          source_date: null,
          last_synced_at: null,
          sample_count: null,
          ...changes,
        },
      ],
    });
    expectInvalid(invalidScore({ score: 101 }), "score must be between 0 and 100");
    expectInvalid(invalidScore({ sample_count: 0 }), "sample_count must be a positive integer");
    expectInvalid(invalidScore({ notes: 7 }), "notes must be a string or null");
    expectInvalid(
      invalidScore({ thinking_level: "turbo" }),
      "thinking_level must be one of",
    );
  });
});

describe("GRPO eval permutations", () => {
  it("samples a deterministic shuffled permutation of five to ten unique cards", () => {
    const source = snapshot();
    const first = createEvalPermutation({ snapshot: source, seed: 12345 });
    const repeated = createEvalPermutation({ snapshot: source, seed: 12345 });
    const other = createEvalPermutation({ snapshot: source, seed: 54321 });

    expect(first).toEqual(repeated);
    expect(first).not.toEqual(other);
    expect(first.evals.length).toBeGreaterThanOrEqual(5);
    expect(first.evals.length).toBeLessThanOrEqual(10);
    expect(new Set(first.evals.map((card) => card.id)).size).toBe(
      first.evals.length,
    );
    expect(first).not.toHaveProperty("cardCount");
    expect(first).not.toHaveProperty("selectedEvalIds");
    expect(first.evals.every((card) => card.description.startsWith("Description"))).toBe(true);
    expect(source.cards[0]?.scores[0]?.score).toBe(30);
  });

  it("uses every usable card across seeded groups while never sampling unusable cards", () => {
    const source = createEvalCatalogSnapshot({
      routerId: "rtr_training",
      capturedAt: "2026-07-14T00:00:00Z",
      catalog: [
        ...Array.from({ length: 33 }, (_, index) => catalogCard(index)),
        catalogCard(90, { updatedAt: null, scores: 0 }),
        catalogCard(91, { scores: 0 }),
      ],
    });
    const seen = new Set<string>();
    const counts = new Set<number>();
    for (let seed = 0; seed < 300; seed += 1) {
      const permutation = createEvalPermutation({ snapshot: source, seed });
      permutation.evals.forEach((card) => seen.add(card.id));
      counts.add(permutation.evals.length);
    }

    expect(seen).toEqual(
      new Set(Array.from({ length: 33 }, (_, index) => `evl_public_${String(index).padStart(2, "0")}`)),
    );
    expect(counts).toEqual(new Set([5, 6, 7, 8, 9, 10]));
    expect(seen.has("evl_public_90")).toBe(false);
    expect(seen.has("evl_public_91")).toBe(false);
  });

  it("records synthetic and sample-count jitter without changing score ranges", () => {
    const source = createEvalCatalogSnapshot({
      routerId: "rtr_training",
      capturedAt: "2026-07-14T00:00:00Z",
      catalog: [
        catalogCard(0, { sampleCount: 100 }),
        ...Array.from({ length: 4 }, (_, index) => catalogCard(index + 1)),
      ],
    });
    const permutation = createEvalPermutation({
      snapshot: source,
      seed: 7,
      minCardCount: 5,
      maxCardCount: 5,
    });
    const sampled = permutation.evals.flatMap((card) => card.scores);
    const statistical = sampled.find((score) => score.sample_count === 100);
    const synthetic = sampled.find((score) => score.sample_count === null);

    expect(statistical?.jitter).toMatchObject({
      raw_score: expect.any(Number),
      scale_kind: "binomial_standard_error",
    });
    expect(statistical?.jitter).not.toHaveProperty("jittered_score");
    expect(statistical?.jitter).not.toHaveProperty("seed");
    expect(synthetic?.jitter).toMatchObject({
      scale: 1,
      scale_kind: "synthetic_range_fraction",
    });
    expect(sampled.every((score) => score.score >= 0 && score.score <= 100)).toBe(true);
  });
});

describe("stratified eval permutations", () => {
  const ids = (start: number, count: number) =>
    Array.from({ length: count }, (_, i) => `evl_public_${String(start + i).padStart(2, "0")}`);
  const strata = {
    relevantIds: ids(0, 12),
    distractorIds: ids(12, 8),
    relevantRange: [5, 7] as [number, number],
    distractorRange: [3, 5] as [number, number],
  };

  it("draws bounded counts from each stratum and stays inside the pool", () => {
    const source = snapshot(20);
    const relevant = new Set(strata.relevantIds);
    const distractors = new Set(strata.distractorIds);
    for (const seed of [7, 42, 99, 1234]) {
      const permutation = createEvalPermutation({ snapshot: source, seed, strata });
      const drawnRelevant = permutation.evals.filter((card) => relevant.has(card.id));
      const drawnDistractors = permutation.evals.filter((card) => distractors.has(card.id));
      expect(drawnRelevant.length).toBeGreaterThanOrEqual(5);
      expect(drawnRelevant.length).toBeLessThanOrEqual(7);
      expect(drawnDistractors.length).toBeGreaterThanOrEqual(3);
      expect(drawnDistractors.length).toBeLessThanOrEqual(5);
      expect(drawnRelevant.length + drawnDistractors.length).toBe(permutation.evals.length);
      expect(permutation.minCardCount).toBe(8);
      expect(permutation.maxCardCount).toBe(12);
    }
  });

  it("is deterministic per seed", () => {
    const source = snapshot(20);
    const first = createEvalPermutation({ snapshot: source, seed: 42, strata });
    const repeated = createEvalPermutation({ snapshot: source, seed: 42, strata });
    expect(repeated.evals.map((card) => card.id)).toEqual(first.evals.map((card) => card.id));
  });

  it("rejects overlapping strata and starved strata", () => {
    const source = snapshot(20);
    expect(() =>
      createEvalPermutation({
        snapshot: source,
        seed: 1,
        strata: { ...strata, distractorIds: [strata.relevantIds[0]!] },
      }),
    ).toThrow("cannot be both relevant and a distractor");
    expect(() =>
      createEvalPermutation({
        snapshot: source,
        seed: 1,
        strata: { ...strata, distractorIds: ["evl_public_98", "evl_public_99", "evl_public_97"] },
      }),
    ).toThrow("at least 3 usable distractor eval cards");
  });

  it("fails explicitly when the candidate universe has fewer than five usable cards", () => {
    expect(() => createEvalPermutation({ snapshot: snapshot(4), seed: 1 })).toThrow(
      "requires at least 5 usable public eval cards, got 4",
    );
    expect(() =>
      createEvalPermutation({
        snapshot: snapshot(),
        seed: 1,
        minCardCount: 4,
        maxCardCount: 10,
      }),
    ).toThrow("must stay within 5–10");
    expect(() =>
      createEvalPermutation({
        snapshot: snapshot(),
        seed: 1,
        minCardCount: 7.5,
      }),
    ).toThrow("count bounds must be integers");
    expect(() =>
      createEvalPermutation({
        snapshot: snapshot(),
        seed: 1,
        minCardCount: 9,
        maxCardCount: 8,
      }),
    ).toThrow("Minimum eval card count exceeds maximum");
    expect(() => createEvalPermutation({ snapshot: snapshot(), seed: 1.5 })).toThrow(
      "seed must be a safe integer",
    );
    expect(() =>
      createEvalPermutation({
        snapshot: snapshot(),
        seed: 1,
        syntheticJitterFraction: -0.1,
      }),
    ).toThrow("syntheticJitterFraction must be a finite non-negative number");
  });
});

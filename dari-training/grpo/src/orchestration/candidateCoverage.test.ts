import { describe, expect, it, vi } from "vitest";

import type {
  ProductionInteractionRequest,
  ProductionRoutingCandidate,
} from "../routing/productionRouting.js";
import type { JsonObject } from "../types.js";
import {
  auditCandidateEvalCoverage,
  constrainProductionRoutingExperiment,
  requireEligibleCandidates,
} from "./candidateCoverage.js";
import { createEvalCatalogSnapshot } from "./evalPermutation.js";

const candidates: ProductionRoutingCandidate[] = [
  { model: "provider/model-a", reasoningEffort: "max" },
  { model: "provider/model-b", reasoningEffort: "high" },
  { model: "provider/model-c", reasoningEffort: "max" },
];

function score(candidate: ProductionRoutingCandidate): {
  model_id: string;
  thinking_level: string;
} {
  return {
    model_id: candidate.model,
    thinking_level: candidate.reasoningEffort,
  };
}

function card(
  index: number,
  scores: Array<{ model_id: string; thinking_level: string | null }>,
  updatedAt: string | null = "2026-07-20T00:00:00Z",
): JsonObject {
  return {
    id: `eval-${index}`,
    name: `Eval ${index}`,
    description: `Description ${index}`,
    min_score: 0,
    max_score: 100,
    source_id: "test",
    source_name: "Test",
    source_url: "https://example.test",
    harness: "test",
    updated_at: updatedAt,
    scores: scores.map((score) => ({
      ...score,
      score: 50,
      notes: null,
      source_row_name: null,
      source_date: null,
      last_synced_at: null,
      sample_count: null,
    })),
  };
}

describe("GRPO candidate eval coverage", () => {
  it("keeps candidates scored on at least the configured number of usable cards", () => {
    const snapshot = createEvalCatalogSnapshot({
      routerId: "router",
      capturedAt: "2026-07-20T00:00:00Z",
      catalog: [
        card(1, [
          score(candidates[0]!),
          score(candidates[1]!),
          { model_id: candidates[2]!.model, thinking_level: null },
        ]),
        card(2, [score(candidates[0]!), score(candidates[1]!)]),
        card(3, [
          score(candidates[0]!),
          { model_id: candidates[2]!.model, thinking_level: null },
        ]),
        card(4, [{ model_id: candidates[2]!.model, thinking_level: null }]),
        card(5, []),
        card(6, [score(candidates[1]!)], null),
      ],
    });

    const audit = auditCandidateEvalCoverage({
      cards: snapshot.cards,
      candidates,
      minimumScoreCount: 3,
    });

    expect(audit).toMatchObject({
      catalogCardCount: 6,
      usableCardCount: 4,
      eligibleCandidates: [candidates[0], candidates[2]],
      candidates: [
        { scoredUsableCardCount: 3, coverageFraction: 0.75, eligible: true },
        { scoredUsableCardCount: 2, coverageFraction: 0.5, eligible: false },
        { scoredUsableCardCount: 3, coverageFraction: 0.75, eligible: true },
      ],
    });
    expect(requireEligibleCandidates(audit)).toEqual([candidates[0], candidates[2]]);
  });

  it("fails closed when the audit leaves fewer than two actions", () => {
    const snapshot = createEvalCatalogSnapshot({
      routerId: "router",
      capturedAt: "2026-07-20T00:00:00Z",
      catalog: [
        card(1, [score(candidates[0]!)]),
        card(2, [score(candidates[0]!)]),
        card(3, []),
      ],
    });
    const audit = auditCandidateEvalCoverage({
      cards: snapshot.cards,
      candidates,
      minimumScoreCount: 2,
    });

    expect(() => requireEligibleCandidates(audit)).toThrow(
      "at least two candidates with public-eval score coverage",
    );
  });

  it("uses an inclusive default threshold of seven scored cards", () => {
    const snapshot = createEvalCatalogSnapshot({
      routerId: "router",
      capturedAt: "2026-07-20T00:00:00Z",
      catalog: Array.from({ length: 7 }, (_, index) =>
        card(index, [
          score(candidates[0]!),
          score(candidates[2]!),
          ...(index < 6 ? [score(candidates[1]!)] : []),
        ])
      ),
    });

    const audit = auditCandidateEvalCoverage({
      cards: snapshot.cards,
      candidates,
    });

    expect(audit.minimumScoreCount).toBe(7);
    expect(audit.eligibleCandidates).toEqual([candidates[0], candidates[2]]);
  });

  it("counts an imputed card only when the full scorecard can resolve it", () => {
    const target = {
      model: "provider/target",
      reasoningEffort: "medium",
    } satisfies ProductionRoutingCandidate;
    const snapshot = createEvalCatalogSnapshot({
      routerId: "router",
      capturedAt: "2026-07-20T00:00:00Z",
      catalog: [
        card(1, [{ model_id: target.model, thinking_level: "low" }]),
        card(2, [
          { model_id: "provider/ratio-source", thinking_level: "low" },
          { model_id: "provider/ratio-source", thinking_level: "medium" },
        ]),
      ],
    });

    const audit = auditCandidateEvalCoverage({
      cards: snapshot.cards,
      candidates: [target],
      minimumScoreCount: 1,
      imputeEvalScores: true,
    });

    expect(audit.candidates[0]).toMatchObject({
      scoredUsableCardCount: 1,
      eligible: true,
    });
  });

  it("does not treat model presence as successful imputation", () => {
    const target = {
      model: "provider/target",
      reasoningEffort: "medium",
    } satisfies ProductionRoutingCandidate;
    const snapshot = createEvalCatalogSnapshot({
      routerId: "router",
      capturedAt: "2026-07-20T00:00:00Z",
      catalog: [
        card(1, [{ model_id: target.model, thinking_level: "high" }]),
        card(2, [{ model_id: "provider/other", thinking_level: "high" }]),
      ],
    });

    const audit = auditCandidateEvalCoverage({
      cards: snapshot.cards,
      candidates: [target],
      minimumScoreCount: 1,
      imputeEvalScores: true,
    });

    expect(audit.candidates[0]).toMatchObject({
      scoredUsableCardCount: 0,
      eligible: false,
    });
  });

  it("pins every production routing call to the audited candidate set", async () => {
    const buildRoutingState = vi.fn(async () => ({ routing: {}, selectorInput: {} }));
    const runRoutedInteraction = vi.fn(async () => ({
      routing: { selectedModel: candidates[0]!.model, reasoningEffort: "max", reason: "" },
      output: {},
    }));
    const constrained = constrainProductionRoutingExperiment(
      {
        publicEvalCatalog: [],
        sourceRoutingStrategy: "dari",
        speculativeRouting: false,
        buildRoutingState,
        runRoutedInteraction,
      },
      [candidates[0]!, candidates[2]!],
    );

    await constrained.buildRoutingState({
      interaction: emptyInteraction(),
      evals: [],
      candidates: [candidates[1]!],
    });
    await constrained.runRoutedInteraction({
      interaction: emptyInteraction(),
      evals: [],
      selectorBackend: {
        selectorModel: "test",
        contextWindowChars: async () => 16000,
        select: vi.fn(),
      },
      candidates: [candidates[1]!],
    });

    expect(buildRoutingState).toHaveBeenCalledWith(
      expect.objectContaining({ candidates: [candidates[0], candidates[2]] }),
    );
    expect(runRoutedInteraction).toHaveBeenCalledWith(
      expect.objectContaining({ candidates: [candidates[0], candidates[2]] }),
    );
  });
});

function emptyInteraction(): ProductionInteractionRequest {
  return {
    sourceProtocol: "openai_chat",
    model: "dari/routing",
    items: [],
    tools: [],
    parallelToolCalls: false,
    generation: {},
    stream: false,
  };
}

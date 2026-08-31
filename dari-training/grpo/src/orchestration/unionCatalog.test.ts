import { describe, expect, it } from "vitest";

import type { JsonObject } from "../types.js";
import { buildUnionEvalCatalog } from "./unionCatalog.js";

function card(
  id: string,
  scores: Array<{ model_id: string; thinking_level: string | null; score: number }>,
  metadata: JsonObject = {},
): JsonObject {
  return {
    id,
    name: `Card ${id}`,
    min_score: 0,
    max_score: 100,
    ...metadata,
    scores,
  };
}

describe("buildUnionEvalCatalog", () => {
  it("unions score rows across sets, first source fixing card and row order", () => {
    const union = buildUnionEvalCatalog([
      {
        key: "setA",
        catalog: [
          card("evl_1", [
            { model_id: "provider/model-a", thinking_level: "max", score: 10 },
            { model_id: "provider/model-b", thinking_level: null, score: 20 },
          ]),
          card("evl_2", [{ model_id: "provider/model-a", thinking_level: "max", score: 30 }]),
        ],
      },
      {
        key: "setB",
        catalog: [
          card("evl_1", [
            { model_id: "provider/model-b", thinking_level: null, score: 20 },
            { model_id: "provider/model-c", thinking_level: "low", score: 40 },
          ]),
          card("evl_2", [{ model_id: "provider/model-c", thinking_level: "high", score: 50 }]),
        ],
      },
    ]);

    expect(union.map((entry) => entry["id"])).toEqual(["evl_1", "evl_2"]);
    expect((union[0]!["scores"] as JsonObject[]).map((row) => row["model_id"])).toEqual([
      "provider/model-a",
      "provider/model-b",
      "provider/model-c",
    ]);
    expect((union[1]!["scores"] as JsonObject[]).map((row) => row["model_id"])).toEqual([
      "provider/model-a",
      "provider/model-c",
    ]);
  });

  it("treats the same model at different thinking levels as distinct rows", () => {
    const union = buildUnionEvalCatalog([
      {
        key: "setA",
        catalog: [card("evl_1", [{ model_id: "provider/model-a", thinking_level: "low", score: 10 }])],
      },
      {
        key: "setB",
        catalog: [card("evl_1", [{ model_id: "provider/model-a", thinking_level: "high", score: 30 }])],
      },
    ]);
    expect((union[0]!["scores"] as JsonObject[]).map((row) => row["thinking_level"])).toEqual([
      "low",
      "high",
    ]);
  });

  it("rejects conflicting duplicate score rows instead of choosing one", () => {
    expect(() =>
      buildUnionEvalCatalog([
        {
          key: "setA",
          catalog: [card("evl_1", [{ model_id: "provider/model-a", thinking_level: "max", score: 10 }])],
        },
        {
          key: "setB",
          catalog: [card("evl_1", [{ model_id: "provider/model-a", thinking_level: "max", score: 11 }])],
        },
      ]),
    ).toThrow(/conflicting score rows for provider\/model-a\/max between setA and setB/);
  });

  it("accepts byte-identical duplicate rows without duplicating them", () => {
    const row = { model_id: "provider/model-a", thinking_level: "max", score: 10 };
    const union = buildUnionEvalCatalog([
      { key: "setA", catalog: [card("evl_1", [row])] },
      { key: "setB", catalog: [card("evl_1", [{ ...row }])] },
    ]);
    expect(union[0]!["scores"]).toHaveLength(1);
  });

  it("rejects conflicting card metadata", () => {
    expect(() =>
      buildUnionEvalCatalog([
        { key: "setA", catalog: [card("evl_1", [], { max_score: 100 })] },
        { key: "setB", catalog: [card("evl_1", [], { max_score: 90 })] },
      ]),
    ).toThrow(/Card evl_1 has conflicting metadata between setA and setB/);
  });

  it("rejects catalogs whose card ids differ or are reordered", () => {
    expect(() =>
      buildUnionEvalCatalog([
        { key: "setA", catalog: [card("evl_1", []), card("evl_2", [])] },
        { key: "setB", catalog: [card("evl_2", []), card("evl_1", [])] },
      ]),
    ).toThrow(/setB does not carry the same card ids in the same order as setA/);
  });
});

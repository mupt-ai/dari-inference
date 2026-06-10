import { expect, test } from "bun:test";

import type { EvalSummary } from "../src/lib/auth";
import { buildEvalGroups } from "../src/lib/routerEvalGroups";

test("keeps existing org evals distinct from filtered-out org evals", () => {
  const groups = buildEvalGroups(
    [
      evalSummary({
        id: "evl_org",
        name: "Custom coding scorecard",
        visibility: "organization",
        source_kind: "user_upload",
      }),
      evalSummary({
        id: "evl_public",
        name: "SWE-Bench Pro Public",
        visibility: "global",
        source_kind: "dari_curated",
      }),
    ],
    "swe"
  );

  expect(groups[0]).toMatchObject({
    label: "Your Evals",
    items: [],
    totalItems: 1,
  });
  expect(groups[1].items.map((item) => item.id)).toEqual(["evl_public"]);
});

function evalSummary(
  overrides: Pick<EvalSummary, "id" | "name" | "visibility" | "source_kind">
): EvalSummary {
  return {
    description: null,
    min_score: 0,
    max_score: 100,
    organization_id: null,
    created_by_user_id: null,
    row_count: 1,
    created_at: "2026-06-10T00:00:00Z",
    updated_at: "2026-06-10T00:00:00Z",
    deleted_at: null,
    ...overrides,
  };
}

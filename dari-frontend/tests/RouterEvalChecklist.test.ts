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
        row_count: 2,
      }),
      evalSummary({
        id: "evl_public_larger",
        name: "LiveCodeBench",
        visibility: "global",
        source_kind: "dari_curated",
        row_count: 10,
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

test("shows at most six evals per tab and searches the full list", () => {
  const evals = [
    ...Array.from({ length: 6 }, (_, index) =>
      evalSummary({
        id: `evl_org_${index}`,
        name: `Your Eval ${index}`,
        visibility: "organization",
        source_kind: "user_upload",
      }),
    ),
    evalSummary({
      id: "evl_org_coding",
      name: "Private Coding Eval",
      visibility: "organization",
      source_kind: "user_upload",
    }),
    ...Array.from({ length: 6 }, (_, index) =>
      evalSummary({
        id: `evl_public_${index}`,
        name: `Public Eval ${index}`,
        visibility: "global",
        source_kind: "dari_curated",
        row_count: 10 - index,
      }),
    ),
    evalSummary({
      id: "evl_public_coding",
      name: "Public Coding Eval",
      visibility: "global",
      source_kind: "dari_curated",
      row_count: 1,
    }),
  ];

  const defaultGroups = buildEvalGroups(evals, "");
  expect(defaultGroups[0].items).toHaveLength(6);
  expect(defaultGroups[0].matchingItemCount).toBe(7);
  expect(defaultGroups[1].items).toHaveLength(6);
  expect(defaultGroups[1].matchingItemCount).toBe(7);
  const defaultIds = defaultGroups.flatMap((group) =>
    group.items.map((item) => item.id),
  );
  expect(defaultIds).not.toContain("evl_org_coding");
  expect(defaultIds).not.toContain("evl_public_coding");

  const searchGroups = buildEvalGroups(evals, "coding");
  expect(searchGroups[0].items.map((item) => item.id)).toEqual([
    "evl_org_coding",
  ]);
  expect(searchGroups[1].items.map((item) => item.id)).toEqual([
    "evl_public_coding",
  ]);
});

test("orders public evals by score count then name", () => {
  const groups = buildEvalGroups(
    [
      evalSummary({
        id: "evl_lower",
        name: "Zeta",
        visibility: "global",
        source_kind: "dari_curated",
        row_count: 1,
      }),
      evalSummary({
        id: "evl_alpha",
        name: "Alpha",
        visibility: "global",
        source_kind: "dari_curated",
        row_count: 3,
      }),
      evalSummary({
        id: "evl_beta",
        name: "Beta",
        visibility: "global",
        source_kind: "dari_curated",
        row_count: 3,
      }),
    ],
    ""
  );

  expect(groups[1].items.map((item) => item.id)).toEqual([
    "evl_alpha",
    "evl_beta",
    "evl_lower",
  ]);
});

function evalSummary(
  overrides: Pick<EvalSummary, "id" | "name" | "visibility" | "source_kind"> &
    Partial<Pick<EvalSummary, "row_count">>
): EvalSummary {
  return {
    description: null,
    min_score: 0,
    max_score: 100,
    source_url: null,
    organization_id: null,
    created_by_user_id: null,
    row_count: overrides.row_count ?? 1,
    created_at: "2026-06-10T00:00:00Z",
    updated_at: "2026-06-10T00:00:00Z",
    deleted_at: null,
    ...overrides,
  };
}

import { expect, test } from "bun:test";

import type { EvalSummary } from "../src/lib/auth";
import {
  evalIdsForWorkloadPreset,
  evalNamesForIds,
  ROUTER_WORKLOAD_PRESETS,
} from "../src/lib/routerEvalPresets";

test("workload presets select only evals available to the organization", () => {
  const evals = [
    evalSummary("evl_public_vals_swe_bench_verified"),
    evalSummary("evl_public_vals_terminal_bench_2_1"),
    evalSummary("evl_private_coding", "org_1"),
  ];

  expect(evalIdsForWorkloadPreset("coding", evals)).toEqual([
    "evl_public_vals_swe_bench_verified",
    "evl_public_vals_terminal_bench_2_1",
  ]);
});

test("workload presets cover coding, visual, and general work", () => {
  expect(ROUTER_WORKLOAD_PRESETS.map((preset) => preset.label)).toEqual([
    "Coding",
    "Visual / Computer Use",
    "General Work",
  ]);
});

test("benchmark previews use names from the fetched eval catalog", () => {
  const evals = [
    { ...evalSummary("evl_a"), name: "SWE-Bench Verified" },
    { ...evalSummary("evl_b"), name: "Terminal-Bench 2.1" },
  ];

  expect(evalNamesForIds(["evl_b", "evl_a", "evl_missing"], evals)).toEqual([
    "Terminal-Bench 2.1",
    "SWE-Bench Verified",
    "evl_missing",
  ]);
});

function evalSummary(id: string, organizationId: string | null = null): EvalSummary {
  return {
    id,
    name: id,
    description: null,
    min_score: 0,
    max_score: 100,
    source_url: null,
    source_name: null,
    organization_id: organizationId,
    created_by_user_id: null,
    row_count: 1,
    created_at: "2026-06-22T00:00:00Z",
    updated_at: "2026-06-22T00:00:00Z",
    deleted_at: null,
  };
}

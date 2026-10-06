import { expect, test } from "bun:test";

import type { EvalScore, EvalSummary } from "../src/lib/auth";
import {
  evalResultRows,
  modelVendor,
  sortEvalResultRows,
} from "../src/lib/evalResults";
import {
  evalMatchesSearch,
  groupPublicEvalsBySource,
} from "../src/lib/evalSourceGroups";

function score(
  id: string,
  modelId: string,
  value: number,
  metadata: Record<string, unknown> = {},
): EvalScore {
  return {
    id,
    row_index: 0,
    model_id: modelId,
    score: value,
    notes: null,
    thinking_level: null,
    metadata_json: metadata,
    created_at: "2026-10-04T00:00:00Z",
  };
}

function summary(id: string, sourceName: string | null, name = id): EvalSummary {
  return {
    id,
    name,
    description: `${name} description`,
    min_score: 0,
    max_score: 100,
    source_url: null,
    source_name: sourceName,
    organization_id: null,
    created_by_user_id: null,
    row_count: 1,
    models: [],
    picks: [],
    created_at: "2026-10-04T00:00:00Z",
    updated_at: "2026-10-04T00:00:00Z",
    deleted_at: null,
  };
}

test("result rows rank by score and mark the priced Pareto frontier", () => {
  const rows = evalResultRows(
    [
      score("cheap", "openai/gpt-6-luna", 51, { cost_per_task_usd: 0.02 }),
      score("dominated", "moonshotai/Kimi-K3", 50, { cost_per_task_usd: 1.2 }),
      score("best", "anthropic/claude-opus-5-5", 80, { cost_per_task_usd: 1.4 }),
      score("unpriced", "google/gemini-3-pro", 90),
    ],
    (modelId) => modelId.toUpperCase(),
  );

  expect(rows.map((row) => row.id)).toEqual(["unpriced", "best", "cheap", "dominated"]);
  expect(rows.filter((row) => row.onFrontier).map((row) => row.id)).toEqual([
    "best",
    "cheap",
  ]);
  expect(rows[1]?.label).toBe("ANTHROPIC/CLAUDE-OPUS-5-5");
  expect(rows[0]?.cost).toBeNull();
});

test("cost sorting keeps unpriced rows last in both directions", () => {
  const rows = evalResultRows(
    [
      score("a", "openai/a", 1, { cost_per_task_usd: 2 }),
      score("b", "openai/b", 2),
      score("c", "openai/c", 3, { cost_per_task_usd: 1 }),
    ],
    (modelId) => modelId,
  );

  const ids = (direction: "asc" | "desc") =>
    sortEvalResultRows(rows, { column: "cost", direction }).map((row) => row.id);
  expect(ids("asc")).toEqual(["c", "a", "b"]);
  expect(ids("desc")).toEqual(["a", "c", "b"]);
});

test("vendors come from the model namespace, with a fallback for unknown ones", () => {
  expect(modelVendor("zai-org/GLM-5.3").name).toBe("Z.ai");
  expect(modelVendor("acme/model").name).toBe("acme");
  expect(modelVendor("bare-model").name).toBe("Other");
});

test("SelfBench leads the public sources and search matches source names", () => {
  const evals = [
    summary("aa", "Artificial Analysis"),
    summary("sb", "SelfBench", "getsentry/sentry"),
    summary("other", null),
  ];

  expect(groupPublicEvalsBySource(evals).map((group) => group.label)).toEqual([
    "SelfBench",
    "Artificial Analysis",
    "Other Public Evals",
  ]);
  expect(evals.filter((item) => evalMatchesSearch(item, "selfBENCH"))).toEqual([
    evals[1],
  ]);
  expect(evals.filter((item) => evalMatchesSearch(item, "  "))).toHaveLength(3);
});

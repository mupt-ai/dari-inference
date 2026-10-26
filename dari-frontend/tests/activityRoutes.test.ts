import { expect, test } from "bun:test";

import { routeLabel } from "../src/lib/reasoning";
import type { RoutingActivityModel } from "../src/lib/routingActivity";
import { modelRouteKey } from "../src/routes/observability/modelColors";
import { sortModels } from "../src/routes/observability/modelsRoutingTableData";

test("formats compact route labels with the thinking level when known", () => {
  expect(routeLabel("openai/gpt-5.5", "xhigh")).toBe(
    "openai/gpt-5.5 · Extra High",
  );
  expect(routeLabel("openai/gpt-5.5", null)).toBe("openai/gpt-5.5");
});

test("route keys distinguish thinking levels", () => {
  expect(modelRouteKey("openai/gpt-5.5", "high", "openai")).not.toBe(
    modelRouteKey("openai/gpt-5.5", "xhigh", "openai"),
  );
});

test("model sort tie-breaks by thinking level order", () => {
  const rows = [
    model("openai/gpt-5.5", "xhigh"),
    model("anthropic/claude", "high"),
    model("openai/gpt-5.5", "low"),
    model("openai/gpt-5.5", null),
  ];
  const levels = (sorted: RoutingActivityModel[]) =>
    sorted.map((row) => [row.model, row.thinking_level]);

  expect(levels(sortModels(rows, { column: "model", direction: "asc" }))).toEqual([
    ["anthropic/claude", "high"],
    ["openai/gpt-5.5", null],
    ["openai/gpt-5.5", "low"],
    ["openai/gpt-5.5", "xhigh"],
  ]);
  expect(levels(sortModels(rows, { column: "steps", direction: "desc" }))).toEqual([
    ["anthropic/claude", "high"],
    ["openai/gpt-5.5", null],
    ["openai/gpt-5.5", "low"],
    ["openai/gpt-5.5", "xhigh"],
  ]);
});

function model(
  name: string,
  thinking_level: RoutingActivityModel["thinking_level"],
): RoutingActivityModel {
  return {
    model: name,
    thinking_level,
    provider: "openai",
    model_steps: 1,
    provider_input_tokens: 0,
    provider_cache_read_tokens: 0,
    provider_cache_write_tokens: 0,
    provider_output_tokens: 0,
    provider_total_tokens: 0,
    provider_spend_usd: null,
    provider_cost_per_step_usd: null,
    priced_model_steps: 0,
    unpriced_model_steps: 0,
    provider_latency_p95_ms: null,
    non_completed_steps: 0,
    non_completion_rate: 0,
    savings_vs_most_expensive_usd: null,
  };
}

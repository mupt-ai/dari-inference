import { expect, test } from "bun:test";

import type { RoutingActivitySeriesPoint } from "../src/lib/routingActivity";
import { activityMixRows } from "../src/routes/observability/activityModelMix";

const series: RoutingActivitySeriesPoint[] = [
  point({
    model: "openai/gpt-5",
    messages_sent: 4,
    model_steps: 6,
    provider_total_tokens: 1_200,
    provider_spend_usd: "0.48",
  }),
  point({
    model: "anthropic/claude-sonnet",
    messages_sent: 2,
    model_steps: 3,
    provider_total_tokens: 8_400,
    provider_spend_usd: "1.75",
  }),
];

const rows = (...args: Parameters<typeof activityMixRows>) =>
  activityMixRows(...args).map(({ label, value }) => ({ label, value }));

test("model mix values follow the selected activity metric", () => {
  expect(rows(series, "messages", "model")).toEqual([
    { label: "openai/gpt-5", value: 4 },
    { label: "anthropic/claude-sonnet", value: 2 },
  ]);
  expect(rows(series, "tokens", "model")).toEqual([
    { label: "openai/gpt-5", value: 1_200 },
    { label: "anthropic/claude-sonnet", value: 8_400 },
  ]);
  expect(rows(series, "spend", "model")).toEqual([
    { label: "openai/gpt-5", value: 0.48 },
    { label: "anthropic/claude-sonnet", value: 1.75 },
  ]);
});

const leveled = [
  point({ thinking_level: "high", messages_sent: 3, model_steps: 3 }),
  point({ thinking_level: "xhigh", messages_sent: 5, model_steps: 5 }),
  point({ model: "anthropic/claude-sonnet", thinking_level: "high", messages_sent: 1, model_steps: 1 }),
  point({ model: "anthropic/claude-sonnet", messages_sent: 9, model_steps: 9 }),
  point({ thinking_level: "low", messages_sent: 2, model_steps: 2 }),
];

test("a model is one series whatever thinking levels it ran at", () => {
  expect(rows(leveled, "messages", "model")).toEqual([
    { label: "anthropic/claude-sonnet", value: 10 },
    { label: "openai/gpt-5", value: 10 },
  ]);
});

test("thinking levels are their own series, highest first, in colors that do not depend on the data", () => {
  const byLevel = activityMixRows(leveled, "messages", "thinking");
  expect(byLevel.map(({ label, value }) => ({ label, value }))).toEqual([
    { label: "Extra High", value: 5 },
    { label: "High", value: 4 },
    { label: "Low", value: 2 },
    { label: "No Thinking Level", value: 9 },
  ]);
  const high = byLevel.find((row) => row.label === "High")!.color;
  const alone = activityMixRows([leveled[0]!], "messages", "thinking");
  expect(alone).toEqual([{ label: "High", value: 3, color: high }]);
  expect(new Set(byLevel.map((row) => row.color)).size).toBe(4);
});

function point(
  overrides: Partial<RoutingActivitySeriesPoint>,
): RoutingActivitySeriesPoint {
  return {
    bucket_start: "2026-08-27T00:00:00Z",
    model: "openai/gpt-5",
    thinking_level: null,
    provider: "openai",
    messages_sent: 0,
    model_steps: 0,
    provider_input_tokens: 0,
    provider_cache_read_tokens: 0,
    provider_cache_write_tokens: 0,
    provider_output_tokens: 0,
    provider_total_tokens: 0,
    provider_spend_usd: null,
    priced_model_steps: 0,
    unpriced_model_steps: 0,
    ...overrides,
  };
}

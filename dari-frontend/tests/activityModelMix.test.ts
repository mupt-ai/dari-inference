import { expect, test } from "bun:test";

import type { RoutingActivitySeriesPoint } from "../src/lib/routingActivity";
import { activityModelMixRows } from "../src/routes/observability/activityModelMix";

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

test("model mix values follow the selected activity metric", () => {
  expect(activityModelMixRows(series, "messages")).toEqual([
    { label: "openai/gpt-5", value: 4 },
    { label: "anthropic/claude-sonnet", value: 2 },
  ]);
  expect(activityModelMixRows(series, "tokens")).toEqual([
    { label: "openai/gpt-5", value: 1_200 },
    { label: "anthropic/claude-sonnet", value: 8_400 },
  ]);
  expect(activityModelMixRows(series, "spend")).toEqual([
    { label: "openai/gpt-5", value: 0.48 },
    { label: "anthropic/claude-sonnet", value: 1.75 },
  ]);
});

test("model mix splits the same model by thinking level", () => {
  expect(
    activityModelMixRows(
      [
        point({ thinking_level: "high", messages_sent: 3, model_steps: 3 }),
        point({ thinking_level: "xhigh", messages_sent: 5, model_steps: 5 }),
        point({ thinking_level: "high", messages_sent: 1, model_steps: 1 }),
      ],
      "messages",
    ),
  ).toEqual([
    { label: "openai/gpt-5 · Extra High", value: 5 },
    { label: "openai/gpt-5 · High", value: 4 },
  ]);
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

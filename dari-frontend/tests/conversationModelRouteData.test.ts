import { expect, test } from "bun:test";

import type { RoutingConversationStep } from "../src/lib/routingConversations";
import {
  modelRouteDescription,
  modelRouteTotals,
} from "../src/routes/observability/conversationModelRouteData";

test("describes the complete route independently of the loaded steps", () => {
  expect(
    modelRouteDescription(
      [
        { model: "openai/gpt-5.6-sol", thinking_level: "high" },
        { model: "openai/gpt-5.6-sol", thinking_level: "xhigh" },
        { model: "openai/gpt-5.6-terra", thinking_level: null },
      ],
      26,
    ),
  ).toBe("2 Models Used · 3 Route Segments · 26 Model Steps");
});

test("splits route totals by model, thinking level, and provider", () => {
  const step = (
    selected_reasoning_effort: RoutingConversationStep["selected_reasoning_effort"],
  ) =>
    ({
      selected_model: "openai/gpt-5.6-sol",
      selected_reasoning_effort,
      selected_provider: "openai",
      request_kind: "user_message",
      provider_total_tokens: 10,
      provider_spend_usd: "0.5",
    }) as RoutingConversationStep;

  expect(
    modelRouteTotals([step("high"), step("xhigh"), step("high")]).map(
      (total) => [total.thinkingLevel, total.modelSteps, total.tokens],
    ),
  ).toEqual([
    ["high", 2, 20],
    ["xhigh", 1, 10],
  ]);
});

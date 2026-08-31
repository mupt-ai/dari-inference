import { expect, test } from "bun:test";

import { conversationStepRouteMetadata } from "../src/routes/observability/conversationStepMetadata";

const metadata = {
  selected_model: "openai/gpt-5.6-luna",
  selected_reasoning_effort: "medium" as const,
  selected_provider: "openai-codex",
  received_at: "2026-08-26T12:43:00-07:00",
};

test("shows the selected thinking level with route metadata separators", () => {
  expect(conversationStepRouteMetadata(metadata)).toStartWith(
    "openai/gpt-5.6-luna medium · openai-codex ·",
  );
});

test("omits unavailable thinking levels without leaving an extra separator", () => {
  const formatted = conversationStepRouteMetadata({
    ...metadata,
    selected_reasoning_effort: null,
  });

  expect(formatted).toStartWith("openai/gpt-5.6-luna · openai-codex ·");
  expect(formatted).not.toContain("openai/gpt-5.6-luna  ·");
});

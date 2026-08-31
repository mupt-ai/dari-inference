import { expect, test } from "bun:test";

import { conversationHeaderContext } from "../src/routes/observability/conversationHeaderContext";

const baseConversation = {
  attributed_user_name: "Avyay Varadarajan",
  api_key_label: "Local Thinking Level Preview",
  router_name: "Dari Recommended Router",
  source_protocol: "openai_chat" as const,
  first_at: "2026-08-26T21:37:47.081651+00:00",
};

test("keeps five provenance cells when the api key label is present", () => {
  const cells = conversationHeaderContext(baseConversation);
  expect(cells.map((cell) => cell.label)).toEqual([
    "Owner",
    "API Key",
    "Router",
    "Protocol",
    "Started",
  ]);
  expect(cells[1]).toEqual({
    label: "API Key",
    value: "Local Thinking Level Preview",
  });
});

test("falls back to Deleted API Key instead of dropping the cell", () => {
  const cells = conversationHeaderContext({
    ...baseConversation,
    api_key_label: null,
  });
  expect(cells.map((cell) => cell.label)).toEqual([
    "Owner",
    "API Key",
    "Router",
    "Protocol",
    "Started",
  ]);
  expect(cells[1]).toEqual({ label: "API Key", value: "Deleted API Key" });
});

test("falls back to Shared / Unassigned and Deleted Router labels", () => {
  const cells = conversationHeaderContext({
    ...baseConversation,
    attributed_user_name: null,
    router_name: null,
  });
  expect(cells[0]).toEqual({ label: "Owner", value: "Shared / Unassigned" });
  expect(cells[2]).toEqual({ label: "Router", value: "Deleted Router" });
});

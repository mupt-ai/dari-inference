import { expect, test } from "bun:test";

import { routingConversationParams } from "../src/lib/routingConversationParams";

test("serializes conversation search before server-side pagination", () => {
  const params = routingConversationParams({
    start: new Date("2026-07-20T00:00:00.000Z"),
    end: new Date("2026-07-21T00:00:00.000Z"),
    sourceProtocols: ["openai_responses", "anthropic_messages"],
    search: "Secondary Key",
    sort: { column: "last_active", direction: "desc" },
    limit: 20,
    offset: 40,
  });

  expect(params.get("search")).toBe("Secondary Key");
  expect(params.get("source_scope")).toBe(
    "openai_responses,anthropic_messages",
  );
  expect(params.get("limit")).toBe("20");
  expect(params.get("offset")).toBe("40");
});

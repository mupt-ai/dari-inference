import {
  compactRoutingHistory,
  ROUTER_HISTORY_CHAR_BUDGET,
  ROUTER_USER_MESSAGE_CHAR_CAP,
} from "@mupt-ai/dari-router/policy-engine";
import { describe, expect, it } from "vitest";

import type { JsonObject } from "../types.js";

describe("GRPO selector history compaction", () => {
  it("keeps the instructions and recent context inside the configured budget", () => {
    const messages: JsonObject[] = [
      { role: "system", content: "agent instructions" },
      { role: "assistant", content: `old-${"a".repeat(700)}` },
      { role: "tool", tool_call_id: "call-old", content: `middle-${"b".repeat(700)}` },
      { role: "assistant", content: `latest-start-${"c".repeat(900)}-latest-end` },
    ];

    const compacted = compactRoutingHistory(messages, 700);

    expect(compacted[0]).toEqual({ role: "system", content: "agent instructions" });
    expect(compacted[1]?.["content"]).toContain("Router-only compaction");
    expect(compacted[1]?.["content"]).toMatch(/omitted 2 earlier messages \(~\d+ chars\)/);
    expect(JSON.stringify(compacted)).not.toContain("old-aaa");
    expect(JSON.stringify(compacted)).not.toContain("middle-bbb");
    const latest = JSON.stringify(compacted.at(-1)?.["content"]);
    expect(latest).toContain("latest-start");
    expect(latest).toContain("latest-end");
    expect(latest).toContain("router history truncated");
  });

  it("keeps every user message across a long session, capped, in order", () => {
    const turns: JsonObject[] = [];
    for (let turn = 0; turn < 30; turn += 1) {
      turns.push({ role: "assistant", content: `work-${turn}-${"w".repeat(2_000)}` });
      turns.push({ role: "tool", tool_call_id: `call-${turn}`, content: `output-${turn}-${"o".repeat(2_000)}` });
    }
    const messages: JsonObject[] = [
      { role: "system", content: "agent instructions" },
      { role: "user", content: "first request: add the billing export" },
      ...turns.slice(0, 20),
      { role: "user", content: `middle request-start ${"m".repeat(10_000)} middle request-end` },
      ...turns.slice(20, 40),
      { role: "user", content: "latest request: also cover refunds" },
      ...turns.slice(40),
    ];

    const compacted = compactRoutingHistory(messages, ROUTER_HISTORY_CHAR_BUDGET);
    const serialized = JSON.stringify(compacted);

    expect(serialized.length).toBeLessThanOrEqual(ROUTER_HISTORY_CHAR_BUDGET + 200);
    const users = compacted.filter((message) => message["role"] === "user").map((message) => String(message["content"]));
    expect(users).toHaveLength(3);
    expect(users[0]).toBe("first request: add the billing export");
    expect(users[1]).toContain("middle request-start");
    expect(users[1]).toContain("middle request-end");
    expect(users[1]!.length).toBeLessThanOrEqual(ROUTER_USER_MESSAGE_CHAR_CAP);
    expect(users[2]).toBe("latest request: also cover refunds");
    expect(serialized).toContain("output-29-");
    expect(serialized).not.toContain("work-0-");
    // Every kept tool result sits beside the assistant turn that called it.
    compacted.forEach((message, index) => {
      if (message["role"] === "tool") expect(compacted[index - 1]?.["role"]).toMatch(/assistant|tool/);
    });
  });

  it("keeps the newest user messages when they outgrow half the budget", () => {
    const messages: JsonObject[] = [{ role: "system", content: "agent instructions" }];
    for (let request = 0; request < 20; request += 1) {
      messages.push({ role: "user", content: `request-${request}-${"r".repeat(1_500)}` });
      messages.push({ role: "assistant", content: `reply-${request}` });
    }

    const compacted = compactRoutingHistory(messages, ROUTER_HISTORY_CHAR_BUDGET);
    const users = compacted.filter((message) => message["role"] === "user");

    expect(users.length).toBeGreaterThan(0);
    expect(users.length).toBeLessThan(20);
    expect(String(users.at(-1)?.["content"]).startsWith("request-19-")).toBe(true);
    expect(JSON.stringify(compacted)).not.toContain("request-0-");
  });

  it("never leads the retained tail with an orphaned tool result", () => {
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      {
        role: "assistant",
        content: `calling-${"a".repeat(600)}`,
        tool_calls: [{
          id: "call-orphan",
          type: "function",
          function: { name: "read", arguments: '{"path":"src/index.ts"}' },
        }],
      },
      {
        role: "tool",
        tool_call_id: "call-orphan",
        content: `result-${"b".repeat(600)}`,
      },
    ];

    const compacted = compactRoutingHistory(messages, 512);
    const firstToolIndex = compacted.findIndex((message) => message["role"] === "tool");
    if (firstToolIndex !== -1) {
      expect(compacted[firstToolIndex - 1]?.["tool_calls"]).toBeDefined();
    }
    expect(JSON.stringify(compacted)).not.toContain('"tool_call_id":"call-orphan"');
  });

  it("retains complete recent messages before compacting the boundary", () => {
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      { role: "assistant", content: `boundary-${"a".repeat(900)}-boundary-end` },
      { role: "tool", tool_call_id: "call-new", content: "complete recent result" },
    ];

    const compacted = compactRoutingHistory(messages, 700);

    expect(compacted.at(-1)?.["content"]).toBe("complete recent result");
    expect(compacted.at(-2)?.["content"]).toContain("boundary-");
    expect(compacted.at(-2)?.["content"]).toContain("boundary-end");
  });

  it("preserves images when compacting a multimodal boundary message", () => {
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      {
        role: "user",
        content: [
          { type: "image_url", image_url: { url: "data:image/png;base64,visible-image" } },
          { type: "text", text: `boundary-${"a".repeat(900)}-boundary-end` },
        ],
      },
    ];

    const compacted = JSON.stringify(compactRoutingHistory(messages, 700).at(-1));

    expect(compacted).toContain("data:image/png;base64,visible-image");
    expect(compacted).toContain("boundary-");
    expect(compacted).toContain("boundary-end");
    expect(compacted).toContain("router history truncated");
  });

  it("keeps image parts when no compacted text fits", () => {
    const image = `data:image/png;base64,${"i".repeat(180)}`;
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      {
        role: "user",
        content: [
          { type: "image_url", image_url: { url: image } },
          { type: "text", text: `too-tight-${"a".repeat(900)}` },
        ],
      },
    ];

    const compacted = JSON.stringify(compactRoutingHistory(messages, 900).at(-1));

    expect(compacted).toContain(image);
    expect(compacted).not.toContain("too-tight");
  });

  it("drops escaped compacted text instead of preserved images", () => {
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      {
        role: "user",
        content: [
          { type: "image_url", image_url: { url: "data:image/png;base64,visible-image" } },
          { type: "text", text: "\u0000".repeat(900) },
        ],
      },
    ];

    const compacted = JSON.stringify(compactRoutingHistory(messages, 512).at(-1));

    expect(compacted).toContain("data:image/png;base64,visible-image");
    expect(compacted).not.toContain("\\u0000");
  });

  it("leaves bounded history unchanged and rejects invalid budgets", () => {
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      { role: "assistant", content: "done" },
    ];

    expect(compactRoutingHistory(messages, 10_000)).toEqual(messages);
    expect(() => compactRoutingHistory(messages, 511)).toThrow("at least 512");
  });
});

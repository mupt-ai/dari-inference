import { compactRoutingHistory } from "@mupt-ai/dari-router/policy-engine";
import { describe, expect, it } from "vitest";

import type { JsonObject } from "../types.js";

describe("GRPO selector history compaction", () => {
  it("keeps the task and recent context inside the configured budget", () => {
    const messages: JsonObject[] = [
      { role: "user", content: "original task" },
      { role: "assistant", content: `old-${"a".repeat(700)}` },
      { role: "tool", tool_call_id: "call-old", content: `middle-${"b".repeat(700)}` },
      { role: "assistant", content: `latest-start-${"c".repeat(900)}-latest-end` },
    ];

    const compacted = compactRoutingHistory(messages, 700);

    expect(compacted[0]).toEqual({ role: "user", content: "original task" });
    expect(compacted[1]?.["content"]).toContain("Router-only compaction");
    expect(compacted[1]?.["content"]).toMatch(/omitted 2 earlier messages \(~\d+ chars\)/);
    expect(JSON.stringify(compacted)).not.toContain("old-aaa");
    expect(JSON.stringify(compacted)).not.toContain("middle-bbb");
    const latest = JSON.stringify(compacted.at(-1)?.["content"]);
    expect(latest).toContain("latest-start");
    expect(latest).toContain("latest-end");
    expect(latest).toContain("router history truncated");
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

    const compacted = JSON.stringify(compactRoutingHistory(messages, 512).at(-1));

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

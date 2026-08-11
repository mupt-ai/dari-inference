import { describe, expect, it } from "vitest";

import type { SandboxNodeState } from "../agent/types.js";
import { routingRequestForNodeState } from "./routingRequest.js";

function nodeState(): SandboxNodeState {
  return {
    schemaVersion: 1,
    kind: "sandbox_node_state",
    task: { environment: "swebench_verified", taskId: "task-1" },
    depth: 1,
    createdAt: "2026-07-14T00:00:00Z",
    instructions: "You are a coding agent.",
    messages: [
      {
        role: "user",
        content: [{ type: "text", text: "Fix the test." }],
        timestamp: 1,
      },
      {
        role: "assistant",
        content: [
          { type: "thinking", thinking: "private reasoning" },
          { type: "text", text: "I will inspect it." },
          {
            type: "toolCall",
            id: "call-1",
            name: "read",
            arguments: { path: "src/index.ts" },
          },
        ],
        timestamp: 2,
      },
      {
        role: "toolResult",
        toolCallId: "call-1",
        toolName: "read",
        content: [{ type: "text", text: "export const value = 1;" }],
        isError: false,
        timestamp: 3,
      },
    ],
  } as SandboxNodeState;
}

describe("GRPO production routing request", () => {
  it("converts the live Pi trace into production chat-completions input", () => {
    const request = routingRequestForNodeState(nodeState());

    expect(request["messages"]).toEqual([
      { role: "system", content: "You are a coding agent." },
      { role: "user", content: [{ type: "text", text: "Fix the test." }] },
      {
        role: "assistant",
        content: "I will inspect it.",
        tool_calls: [
          {
            id: "call-1",
            type: "function",
            function: { name: "read", arguments: '{"path":"src/index.ts"}' },
          },
        ],
      },
      {
        role: "tool",
        tool_call_id: "call-1",
        content: [{ type: "text", text: "export const value = 1;" }],
      },
    ]);
    expect(JSON.stringify(request)).not.toContain("private reasoning");
    expect(request["parallel_tool_calls"]).toBe(false);
    expect(request["tools"]).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          type: "function",
          function: expect.objectContaining({ name: "read" }),
        }),
      ]),
    );
  });

  it("passes an explicit prompt cache key through to the provider request", () => {
    const request = routingRequestForNodeState(nodeState(), {
      promptCacheKey: "grpo-cache-key",
    });

    expect(request["prompt_cache_key"]).toBe("grpo-cache-key");
    expect(() => routingRequestForNodeState(nodeState(), { promptCacheKey: "" })).toThrow(
      "prompt cache key must not be empty",
    );
  });

  it("preserves string content and emits null for an empty assistant turn", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "plain prompt", timestamp: 1 },
      { role: "assistant", content: [], timestamp: 2 },
      {
        role: "toolResult",
        toolCallId: "call-2",
        toolName: "read",
        content: [
          { type: "text", text: "visible" },
          { type: "image", data: "hidden", mimeType: "image/png" },
        ],
        isError: false,
        timestamp: 3,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state);
    expect(request["messages"]).toEqual([
      { role: "system", content: "You are a coding agent." },
      { role: "user", content: "plain prompt" },
      { role: "assistant", content: null },
      {
        role: "tool",
        tool_call_id: "call-2",
        content: [
          { type: "text", text: "visible" },
          { type: "image_url", image_url: { url: "data:image/png;base64,hidden" } },
        ],
      },
    ]);
  });

  it("keeps the task and recent context inside an opt-in router history budget", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "original task", timestamp: 1 },
      {
        role: "assistant",
        content: [{ type: "text", text: `old-${"a".repeat(700)}` }],
        timestamp: 2,
      },
      {
        role: "toolResult",
        toolCallId: "call-old",
        toolName: "read",
        content: [{ type: "text", text: `middle-${"b".repeat(700)}` }],
        isError: false,
        timestamp: 3,
      },
      {
        role: "assistant",
        content: [{ type: "text", text: `latest-start-${"c".repeat(900)}-latest-end` }],
        timestamp: 4,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state, { historyCharBudget: 700 });
    const messages = request["messages"] as Array<Record<string, unknown>>;

    expect(messages[0]).toEqual({ role: "system", content: "You are a coding agent." });
    expect(messages[1]).toEqual({ role: "user", content: "original task" });
    expect(messages[2]?.["content"]).toContain("Router-only compaction");
    expect(messages[2]?.["content"]).toMatch(/omitted 2 earlier messages \(~\d+ chars\)/);
    expect(JSON.stringify(messages)).not.toContain("old-aaa");
    expect(JSON.stringify(messages)).not.toContain("middle-bbb");
    const latestContent = JSON.stringify(messages.at(-1)?.["content"]);
    expect(latestContent).toContain("latest-start");
    expect(latestContent).toContain("latest-end");
    expect(latestContent).toContain("router history truncated");
  });

  it("never leads the retained tail with an orphaned tool result", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "original task", timestamp: 1 },
      {
        role: "assistant",
        content: [
          { type: "text", text: `calling-${"a".repeat(600)}` },
          {
            type: "toolCall",
            id: "call-orphan",
            name: "read",
            arguments: { path: "src/index.ts" },
          },
        ],
        timestamp: 2,
      },
      {
        role: "toolResult",
        toolCallId: "call-orphan",
        toolName: "read",
        content: [{ type: "text", text: `result-${"b".repeat(600)}` }],
        isError: false,
        timestamp: 3,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state, { historyCharBudget: 512 });
    const messages = request["messages"] as Array<Record<string, unknown>>;

    const roles = messages.map((message) => message["role"]);
    const firstToolIndex = roles.indexOf("tool");
    if (firstToolIndex !== -1) {
      const prior = messages[firstToolIndex - 1] as Record<string, unknown>;
      expect(prior["tool_calls"]).toBeDefined();
    }
    expect(JSON.stringify(messages)).not.toContain('"tool_call_id":"call-orphan"');
    expect(messages[2]?.["content"]).toContain("Router-only compaction");
  });

  it("retains complete recent messages before compacting the boundary message", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "original task", timestamp: 1 },
      {
        role: "assistant",
        content: [{ type: "text", text: `boundary-${"a".repeat(900)}-boundary-end` }],
        timestamp: 2,
      },
      {
        role: "toolResult",
        toolCallId: "call-new",
        toolName: "read",
        content: [{ type: "text", text: "complete recent result" }],
        isError: false,
        timestamp: 3,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state, { historyCharBudget: 700 });
    const messages = request["messages"] as Array<Record<string, unknown>>;

    expect(messages.at(-1)?.["content"]).toEqual([{ type: "text", text: "complete recent result" }]);
    expect(messages.at(-2)?.["content"]).toContain("boundary-");
    expect(messages.at(-2)?.["content"]).toContain("boundary-end");
  });

  it("preserves image parts when compacting a multimodal boundary message", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "original task", timestamp: 1 },
      {
        role: "user",
        content: [
          { type: "image", mimeType: "image/png", data: "visible-image" },
          { type: "text", text: `boundary-${"a".repeat(900)}-boundary-end` },
        ],
        timestamp: 2,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state, { historyCharBudget: 700 });
    const messages = request["messages"] as Array<Record<string, unknown>>;
    const compacted = JSON.stringify(messages.at(-1));

    expect(compacted).toContain("data:image/png;base64,visible-image");
    expect(compacted).toContain("boundary-");
    expect(compacted).toContain("boundary-end");
    expect(compacted).toContain("router history truncated");
  });

  it("keeps image parts when no compacted text can fit in the remaining budget", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "original task", timestamp: 1 },
      {
        role: "user",
        content: [
          { type: "image", mimeType: "image/png", data: "i".repeat(180) },
          { type: "text", text: `too-tight-${"a".repeat(900)}` },
        ],
        timestamp: 2,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state, { historyCharBudget: 512 });
    const compacted = JSON.stringify((request["messages"] as Array<Record<string, unknown>>).at(-1));

    expect(compacted).toContain(`data:image/png;base64,${"i".repeat(180)}`);
    expect(compacted).not.toContain("too-tight");
  });

  it("drops escaped compacted text instead of dropping preserved image parts", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "original task", timestamp: 1 },
      {
        role: "user",
        content: [
          { type: "image", mimeType: "image/png", data: "visible-image" },
          { type: "text", text: "\u0000".repeat(900) },
        ],
        timestamp: 2,
      },
    ] as typeof state.messages;

    const request = routingRequestForNodeState(state, { historyCharBudget: 512 });
    const compacted = JSON.stringify((request["messages"] as Array<Record<string, unknown>>).at(-1));

    expect(compacted).toContain("data:image/png;base64,visible-image");
    expect(compacted).not.toContain("\\u0000");
  });

  it("leaves already bounded history unchanged", () => {
    const state = nodeState();
    expect(routingRequestForNodeState(state, { historyCharBudget: 10_000 })).toEqual(
      routingRequestForNodeState(state),
    );
  });

  it("rejects an invalid router history budget", () => {
    expect(() => routingRequestForNodeState(nodeState(), { historyCharBudget: 511 })).toThrow(
      "at least 512",
    );
  });

  it("rejects an unsupported trace role", () => {
    const state = nodeState();
    state.messages = [{ role: "system", content: "bad" }] as never;
    expect(() => routingRequestForNodeState(state)).toThrow("Unsupported sandbox message role");
  });
});

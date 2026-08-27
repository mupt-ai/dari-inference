import { describe, expect, it } from "vitest";

import type { SandboxNodeState } from "../agent/types.js";
import {
  interactionRequestForContext,
  interactionRequestForNodeState,
  withInteractionControls,
} from "./interactionRequest.js";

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

describe("GRPO production interaction", () => {
  it("maps the Pi transcript directly to ordered canonical items", () => {
    const interaction = interactionRequestForNodeState(nodeState());

    expect(interaction).toMatchObject({
      sourceProtocol: "openai_chat",
      model: "dari/routing",
      parallelToolCalls: false,
      stream: false,
    });
    expect(interaction.items).toEqual([
      {
        type: "message",
        role: "system",
        content: [{ type: "text", text: "You are a coding agent." }],
        contentShape: "string",
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "text", text: "Fix the test." }],
        contentShape: "parts",
      },
      {
        type: "message",
        role: "assistant",
        content: [{ type: "text", text: "I will inspect it." }],
        contentShape: "string",
      },
      {
        type: "tool_call",
        callId: "call-1",
        kind: "function",
        name: "read",
        input: '{"path":"src/index.ts"}',
      },
      {
        type: "tool_result",
        callId: "call-1",
        kind: "function",
        name: "read",
        output: [{ type: "text", text: "export const value = 1;" }],
        outputShape: "parts",
        isError: false,
      },
    ]);
    expect(interaction.tools).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ kind: "function", name: "read" }),
      ]),
    );
    expect(JSON.stringify(interaction)).not.toContain("private reasoning");
  });

  it("preserves images, empty assistant turns, and tool errors", () => {
    const state = nodeState();
    state.messages = [
      { role: "user", content: "plain prompt", timestamp: 1 },
      { role: "assistant", content: [], timestamp: 2 },
      {
        role: "toolResult",
        toolCallId: "call-2",
        toolName: "read",
        content: [
          { type: "text", text: "failed" },
          { type: "image", data: "image-bytes", mimeType: "image/png" },
        ],
        isError: true,
        timestamp: 3,
      },
    ] as typeof state.messages;

    expect(interactionRequestForNodeState(state).items).toEqual([
      expect.objectContaining({ role: "system" }),
      {
        type: "message",
        role: "user",
        content: [{ type: "text", text: "plain prompt" }],
        contentShape: "string",
      },
      {
        type: "message",
        role: "assistant",
        content: [],
        contentShape: "null",
      },
      {
        type: "tool_result",
        callId: "call-2",
        kind: "function",
        name: undefined,
        output: [
          { type: "text", text: "failed" },
          { type: "image", url: "data:image/png;base64,image-bytes" },
        ],
        outputShape: "parts",
        isError: true,
      },
    ]);
  });

  it("maps Context controls without introducing Chat field names", () => {
    const interaction = interactionRequestForContext(
      {
        systemPrompt: "System",
        messages: [{ role: "user", content: "Hello", timestamp: 1 }],
        tools: [],
      },
      {
        sessionId: "grpo-cache-key",
        temperature: 0.25,
        maxTokens: 512,
        metadata: { trajectory: "trajectory-1" },
      },
    );

    expect(interaction).toMatchObject({
      promptCacheKey: "grpo-cache-key",
      generation: { temperature: 0.25, maxOutputTokens: 512 },
      metadata: { trajectory: "trajectory-1" },
    });
    expect(interaction).not.toHaveProperty("messages");
    expect(interaction).not.toHaveProperty("prompt_cache_key");
  });

  it("applies stream-time controls without mutating the base interaction", () => {
    const base = interactionRequestForNodeState(nodeState(), {
      promptCacheKey: "trajectory-key",
    });
    const controlled = withInteractionControls(base, {
      sessionId: "ignored-context-session",
      temperature: 0.5,
      maxTokens: 1_024,
      metadata: { attempt: 2 },
    });

    expect(controlled).toMatchObject({
      promptCacheKey: "trajectory-key",
      generation: { temperature: 0.5, maxOutputTokens: 1_024 },
      metadata: { attempt: 2 },
    });
    expect(base.generation).toEqual({});
    expect(base.metadata).toBeUndefined();
  });

  it("rejects an empty prompt cache key", () => {
    expect(() => interactionRequestForNodeState(nodeState(), { promptCacheKey: "" }))
      .toThrow("GRPO prompt cache key must not be empty");
  });

  it("preserves an explicit empty system prompt and rejects unsupported roles", () => {
    const state = nodeState();
    state.instructions = "";
    expect(interactionRequestForNodeState(state).items[0]).toEqual({
      type: "message",
      role: "system",
      content: [{ type: "text", text: "" }],
      contentShape: "string",
    });

    state.messages = [{ role: "system", content: "invalid" }] as never;
    expect(() => interactionRequestForNodeState(state)).toThrow(
      "Unsupported sandbox message role",
    );
  });
});

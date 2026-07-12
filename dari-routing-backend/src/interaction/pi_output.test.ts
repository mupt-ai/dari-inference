import { expect, test } from "bun:test";

import { piMessageToInteractionOutput } from "./pi_output";
import type { InteractionRequest, ProviderIdentity } from "./types";

const OPENAI: ProviderIdentity = { provider: "openai", api: "openai-responses", model: "gpt-5.5" };
const CLAUDE: ProviderIdentity = { provider: "anthropic", api: "anthropic-messages", model: "claude-sonnet-4-6" };

test("lifts empty provider output as a canonical assistant message", () => {
  const output = piMessageToInteractionOutput(
    { responseId: "resp_empty", stopReason: "stop", content: [] },
    OPENAI,
    request({})
  );

  expect(output.items).toEqual([
    {
      type: "message",
      role: "assistant",
      content: [{ type: "text", text: "" }],
      contentShape: "parts",
      source: OPENAI,
    },
  ]);
});

test("lifts ordered OpenAI reasoning text and tool calls with native IDs", () => {
  const output = piMessageToInteractionOutput(
    {
      responseId: "resp_123",
      timestamp: 1_700_000_000_000,
      stopReason: "toolUse",
      usage: {
        input: 10,
        output: 4,
        cacheRead: 8,
        cacheWrite: 2,
        totalTokens: 24,
        cost: { input: 1, output: 2, cacheRead: 0.2, cacheWrite: 0.4, total: 3.6 },
      },
      content: [
        {
          type: "thinking",
          thinking: "Readable fallback.",
          thinkingSignature: JSON.stringify({
            type: "reasoning",
            id: "rs_123",
            summary: [{ type: "summary_text", text: "Inspect the file." }],
            content: [{ type: "reasoning_text", text: "Private detail." }],
            encrypted_content: "opaque-openai-state",
          }),
        },
        {
          type: "text",
          text: "I will patch it.",
          textSignature: JSON.stringify({ v: 1, id: "msg_123", phase: "commentary" }),
        },
        {
          type: "toolCall",
          id: "call_123|fc_123",
          name: "repo__read_file",
          arguments: { path: "README.md" },
        },
      ],
    },
    OPENAI,
    request({
      tools: [
        {
          kind: "function",
          namespace: "repo",
          name: "read_file",
          parameters: { type: "object" },
          execution: "harness",
        },
      ],
    })
  );

  expect(output).toEqual({
    responseId: "resp_123",
    createdAtMs: 1_700_000_000_000,
    source: OPENAI,
    items: [
      {
        type: "reasoning",
        id: "rs_123",
        summary: ["Inspect the file."],
        content: ["Private detail."],
        source: OPENAI,
        continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent: "opaque-openai-state" },
      },
      {
        type: "message",
        id: "msg_123",
        role: "assistant",
        content: [{ type: "text", text: "I will patch it." }],
        contentShape: "parts",
        phase: "commentary",
        source: OPENAI,
      },
      {
        type: "tool_call",
        id: "fc_123",
        callId: "call_123",
        kind: "function",
        namespace: "repo",
        name: "read_file",
        input: { path: "README.md" },
        execution: "harness",
        status: "completed",
      },
    ],
    usage: {
      input: 10,
      output: 4,
      cacheRead: 8,
      cacheWrite: 2,
      totalTokens: 24,
      cost: { input: 1, output: 2, cacheRead: 0.2, cacheWrite: 0.4, total: 3.6 },
    },
    stopReason: "tool_use",
  });
});

test("lifts custom tool input and Anthropic thinking state", () => {
  const output = piMessageToInteractionOutput(
    {
      stopReason: "toolUse",
      content: [
        { type: "thinking", thinking: "Check the patch.", thinkingSignature: "claude-signature" },
        { type: "toolCall", id: "toolu_123", name: "apply_patch", arguments: { input: "*** Begin Patch" } },
        { type: "thinking", thinking: "", thinkingSignature: "redacted-state", redacted: true },
      ],
    },
    CLAUDE,
    request({
      tools: [{ kind: "custom", name: "apply_patch", execution: "harness" }],
    })
  );

  expect(output.items).toEqual([
    {
      type: "reasoning",
      summary: ["Check the patch."],
      content: [],
      source: CLAUDE,
      continuation: {
        kind: "anthropic_thinking",
        source: CLAUDE,
        thinking: "Check the patch.",
        signature: "claude-signature",
      },
    },
    {
      type: "tool_call",
      callId: "toolu_123",
      kind: "custom",
      name: "apply_patch",
      input: "*** Begin Patch",
      execution: "harness",
      status: "completed",
    },
    {
      type: "reasoning",
      summary: [],
      content: [],
      source: CLAUDE,
      continuation: { kind: "anthropic_redacted_thinking", source: CLAUDE, data: "redacted-state" },
    },
  ]);
});

test("rejects malformed Pi output instead of silently dropping blocks", () => {
  expect(() =>
    piMessageToInteractionOutput(
      { stopReason: "stop", content: [{ type: "toolCall", name: "read_file", arguments: {} }] },
      OPENAI,
      request({})
    )
  ).toThrow("tool call ID is missing");
});

function request(overrides: Partial<InteractionRequest>): InteractionRequest {
  return {
    sourceProtocol: "openai_responses",
    items: [],
    tools: [],
    generation: {},
    requiredCapabilities: [],
    stream: false,
    ...overrides,
  };
}

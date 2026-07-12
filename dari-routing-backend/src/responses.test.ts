import { expect, test } from "bun:test";

import { decodeUntrustedProviderContinuationState } from "./interaction/provider_continuation_state";
import type { InteractionOutput, ProviderIdentity } from "./interaction/types";
import { responsesResponse } from "./responses";

const OPENAI: ProviderIdentity = { provider: "openai", api: "openai-responses", model: "gpt-5.5" };

test("serializes ordered interaction output with client-carried continuation state", () => {
  const response = responsesResponse({
    id: "request_123",
    model: "openai/gpt-5.5",
    routing: { selectedModel: "openai/gpt-5.5", reason: "reasoning requested" },
    output: interactionOutput({
      responseId: "resp_provider_123",
      items: [
        {
          type: "reasoning",
          id: "rs_123",
          summary: ["Inspect the repository."],
          content: [],
          source: OPENAI,
          continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent: "provider-ciphertext" },
        },
        {
          type: "message",
          id: "msg_123",
          role: "assistant",
          content: [{ type: "text", text: "Reading the file." }],
          contentShape: "parts",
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
    }),
  });

  const output = response.output as Array<Record<string, unknown>>;
  expect(output).toMatchObject([
    {
      type: "reasoning",
      id: "rs_123",
      summary: [{ type: "summary_text", text: "Inspect the repository." }],
    },
    {
      type: "message",
      id: "msg_123",
      role: "assistant",
      content: [{ type: "output_text", text: "Reading the file." }],
    },
    {
      type: "function_call",
      id: "fc_123",
      call_id: "call_123",
      namespace: "repo",
      name: "read_file",
      arguments: JSON.stringify({ path: "README.md" }),
    },
  ]);
  expect(decodeUntrustedProviderContinuationState(String(output[0].encrypted_content))).toEqual({
    kind: "openai_reasoning",
    source: OPENAI,
    encryptedContent: "provider-ciphertext",
  });
});

function interactionOutput(overrides: Partial<InteractionOutput>): InteractionOutput {
  return {
    createdAtMs: 1_700_000_000_000,
    source: OPENAI,
    items: [],
    usage: {
      input: 0,
      output: 0,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: 0,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: "stop",
    ...overrides,
  };
}

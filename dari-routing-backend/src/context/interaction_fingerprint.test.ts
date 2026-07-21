import { prefixChain } from "@dari/router-core";
import { expect, test } from "bun:test";

import type { InteractionOutput, InteractionRequest, ProviderIdentity } from "../interaction/types";
import { openAIResponsesToInteraction } from "../interaction/openai_responses";
import { piMessageToInteractionOutput } from "../interaction/pi_output";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import {
  extendInteractionChain,
  interactionPrefixChain,
  interactionPrefixContext,
  interactionPrefixLookupHashes,
} from "./interaction_fingerprint";
import { interactionToChatCompletions } from "../interaction/chat_completions";

const OPENAI: ProviderIdentity = {
  provider: "openai",
  api: "openai-responses",
  model: "gpt-5.5",
};
const CLAUDE: ProviderIdentity = {
  provider: "anthropic",
  api: "anthropic-messages",
  model: "claude-sonnet-4-6",
};

function request(encryptedContent = "opaque-a"): InteractionRequest {
  return {
    sourceProtocol: "openai_responses",
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "Inspect this." }], contentShape: "parts" },
      {
        type: "reasoning",
        id: "rs_1",
        summary: ["I inspected it."],
        content: [],
        continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent },
      },
      {
        type: "tool_call",
        id: "fc_1",
        callId: "call_1",
        kind: "function",
        name: "read_file",
        input: '{"path":"a.ts"}',
      },
      {
        type: "tool_result",
        callId: "call_1",
        kind: "function",
        name: "read_file",
        output: "contents",
        outputShape: "string",
      },
      { type: "message", role: "user", content: [{ type: "text", text: "Continue." }], contentShape: "parts" },
    ],
    tools: [
      {
        kind: "function",
        name: "read_file",
        parameters: { type: "object", properties: { path: { type: "string" } } },
      },
    ],
    generation: {},
    stream: true,
  };
}

test("Chat-compatible requests retain the established prefix chain", () => {
  const interaction: InteractionRequest = {
    sourceProtocol: "openai_chat",
    items: [
      { type: "message", role: "system", content: [{ type: "text", text: "Be concise." }], contentShape: "string" },
      { type: "message", role: "user", content: [{ type: "text", text: "Hello" }], contentShape: "string" },
      { type: "message", role: "assistant", content: [{ type: "text", text: "Hi" }], contentShape: "string" },
      { type: "message", role: "user", content: [{ type: "text", text: "Next" }], contentShape: "string" },
    ],
    tools: [],
    generation: {},
    stream: false,
  };
  expect(interactionPrefixChain("rtr_1", interaction, OPENAI)).toEqual(
    prefixChain("rtr_1", interactionToChatCompletions(interaction))
  );
});

test("replayed Responses text preserves the provider output prefix", () => {
  const initial = openAIResponsesToInteraction({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Hello" }],
      },
    ],
  });
  const output = piMessageToInteractionOutput(
    { content: [{ type: "text", text: "Hi" }], stopReason: "stop" },
    OPENAI,
    initial
  );
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, false);
  const next = openAIResponsesToInteraction({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Hello" }],
      },
      {
        type: "message",
        role: "assistant",
        content: [{ type: "output_text", text: "Hi" }],
      },
    ],
  });

  expect(interactionPrefixChain("rtr_1", next, OPENAI)[1]).toBe(extension.at(-1) ?? "");
});

test("compatible continuation state changes only its exact provider-visible chain", () => {
  const first = request("opaque-a");
  const second = request("opaque-b");

  expect(interactionPrefixChain("rtr_1", first, OPENAI)).not.toEqual(
    interactionPrefixChain("rtr_1", second, OPENAI)
  );
  expect(interactionPrefixChain("rtr_1", first, CLAUDE)).toEqual(
    interactionPrefixChain("rtr_1", second, CLAUDE)
  );
  expect(interactionPrefixChain("rtr_1", first, null)).toEqual(
    interactionPrefixChain("rtr_1", second, null)
  );
});

test("fingerprints every ordered reasoning state coalesced with a tool call", () => {
  const withReasoning = (encryptedContents: [string, string]): InteractionRequest => ({
    sourceProtocol: "openai_responses",
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "Inspect this." }], contentShape: "parts" },
      {
        type: "tool_call",
        id: "fc_1",
        callId: "call_1",
        kind: "function",
        name: "read_file",
        input: '{"path":"a.ts"}',
      },
      {
        type: "reasoning",
        id: "rs_1",
        summary: [],
        content: [],
        continuation: {
          kind: "openai_reasoning",
          source: OPENAI,
          encryptedContent: encryptedContents[0],
        },
      },
      {
        type: "reasoning",
        id: "rs_2",
        summary: [],
        content: [],
        continuation: {
          kind: "openai_reasoning",
          source: OPENAI,
          encryptedContent: encryptedContents[1],
        },
      },
    ],
    tools: [],
    generation: {},
    stream: true,
  });

  const first = withReasoning(["opaque-first", "opaque-last"]);
  const changedFirst = withReasoning(["opaque-changed", "opaque-last"]);
  const reordered = withReasoning(["opaque-last", "opaque-first"]);

  const firstOpenAI = interactionPrefixChain("rtr_1", first, OPENAI);
  expect(firstOpenAI).not.toEqual(interactionPrefixChain("rtr_1", changedFirst, OPENAI));
  expect(firstOpenAI).not.toEqual(interactionPrefixChain("rtr_1", reordered, OPENAI));
  expect(interactionPrefixChain("rtr_1", first, CLAUDE)).toEqual(
    interactionPrefixChain("rtr_1", changedFirst, CLAUDE)
  );
});

test("lookup hashes include exact continuation and portable provider variants", () => {
  const interaction = request();
  const lookup = new Set(interactionPrefixLookupHashes("rtr_1", interaction));
  const openai = interactionPrefixChain("rtr_1", interaction, OPENAI);
  const claude = interactionPrefixChain("rtr_1", interaction, CLAUDE);

  expect(lookup.has(openai.at(-1) ?? "")).toBe(true);
  expect(lookup.has(claude.at(-1) ?? "")).toBe(true);
  expect(lookup.size).toBeLessThanOrEqual(ROUTING_PREFIX_HASHES_MAX_COUNT);
});

test("Responses tool history exposes both composite and portable lookup variants", () => {
  const interaction: InteractionRequest = {
    sourceProtocol: "openai_responses",
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "Read it." }], contentShape: "parts" },
      {
        type: "tool_call",
        id: "fc_1",
        callId: "call_1",
        kind: "function",
        name: "read_file",
        input: { path: "README.md" },
      },
      {
        type: "tool_result",
        callId: "call_1",
        kind: "function",
        name: "read_file",
        output: "contents",
        outputShape: "string",
      },
    ],
    tools: [],
    generation: {},
    stream: true,
  };
  const lookup = new Set(interactionPrefixLookupHashes("rtr_1", interaction));
  const openai = interactionPrefixChain("rtr_1", interaction, OPENAI);
  const anthropic = interactionPrefixChain("rtr_1", interaction, CLAUDE);

  expect(openai).not.toEqual(anthropic);
  expect(lookup.has(openai.at(-1) ?? "")).toBe(true);
  expect(lookup.has(anthropic.at(-1) ?? "")).toBe(true);
});

test("model chains retain exact provider identities for hit validation", () => {
  const context = interactionPrefixContext(
    "rtr_1",
    request(),
    new Map([
      ["openai/gpt-5.5", OPENAI],
      ["anthropic/claude-sonnet-4-6", CLAUDE],
    ])
  );
  expect(context.chainByModel.get("openai/gpt-5.5")).not.toEqual(
    context.chainByModel.get("anthropic/claude-sonnet-4-6")
  );
  expect(context.targetByModel.get("openai/gpt-5.5")).toEqual(OPENAI);
});

test("completed output extends every ordered provider-visible item deterministically", () => {
  const output: InteractionOutput = {
    responseId: "resp_1",
    createdAtMs: 1,
    source: OPENAI,
    items: [
      {
        type: "reasoning",
        id: "rs_2",
        summary: ["Need one command."],
        content: [],
        source: OPENAI,
        continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent: "opaque-next" },
      },
      {
        type: "tool_call",
        id: "fc_2",
        callId: "call_2",
        kind: "function",
        name: "exec_command",
        input: { cmd: "pwd", login: true, tty: true },
      },
      {
        type: "message",
        id: "msg_2",
        role: "assistant",
        content: [{ type: "text", text: "Done." }],
        contentShape: "parts",
        phase: "final_answer",
        source: OPENAI,
      },
    ],
    usage: {
      input: 1,
      output: 1,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: 2,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: "stop",
  };

  const first = extendInteractionChain("a".repeat(64), output, OPENAI, true);
  expect(first).toHaveLength(2);
  expect(first).toEqual(extendInteractionChain("a".repeat(64), output, OPENAI, true));
  expect(first).not.toEqual(extendInteractionChain("a".repeat(64), output, CLAUDE, true));
});

test("reasoning-first output matches Codex tool-first replay and normalized message depth", () => {
  const initial: InteractionRequest = {
    sourceProtocol: "openai_responses",
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "Run pwd." }], contentShape: "parts" },
    ],
    tools: [
      {
        kind: "function",
        name: "exec_command",
        parameters: { type: "object", properties: { cmd: { type: "string" } } },
      },
    ],
    generation: {},
    stream: true,
  };
  const output: InteractionOutput = {
    responseId: "resp_2",
    createdAtMs: 1,
    source: OPENAI,
    items: [
      {
        type: "reasoning",
        id: "rs_3",
        summary: ["Inspect the task."],
        content: [],
        source: OPENAI,
        continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent: "opaque-third" },
      },
      {
        type: "reasoning",
        id: "rs_4",
        summary: ["Use the terminal."],
        content: [],
        source: OPENAI,
        continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent: "opaque-fourth" },
      },
      {
        type: "tool_call",
        id: "fc_3",
        callId: "call_3",
        kind: "function",
        name: "exec_command",
        input: { cmd: "pwd", login: true, tty: true },
      },
    ],
    usage: {
      input: 1,
      output: 1,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: 2,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: "tool_use",
  };
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, false);
  const next: InteractionRequest = {
    ...initial,
    items: [
      ...initial.items,
      ...[output.items[2], output.items[0], output.items[1]].map((item) =>
        item.type === "tool_call"
          ? { ...item, id: undefined, input: '{"cmd":"pwd","tty":true,"login":true}' }
          : { ...item, id: undefined }
      ),
      {
        type: "tool_result",
        callId: "call_3",
        kind: "function",
        name: "exec_command",
        output: "/repo",
        outputShape: "string",
      },
    ],
  };
  const nextChain = interactionPrefixChain("rtr_1", next, OPENAI);
  const normalizedMessageCount = (interactionToChatCompletions(next).messages ?? [])
    .filter((message) => message.role !== "system" && message.role !== "developer")
    .length;

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length + extension.length - 1]).toBe(extension.at(-1) ?? "");
  expect(nextChain).toHaveLength(normalizedMessageCount);
});

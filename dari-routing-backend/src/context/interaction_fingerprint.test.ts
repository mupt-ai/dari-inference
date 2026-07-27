import { expect, test } from "bun:test";

import { prefixChain } from "@dari/router-core";

import type { InteractionOutput, InteractionRequest, ProviderIdentity } from "../interaction/types";
import { chatCompletionsToInteraction } from "../protocol/input/chat_completions";
import { anthropicMessagesToInteraction } from "../protocol/input/anthropic_messages";
import { openAIResponsesToInteraction } from "../protocol/input/openai_responses";
import { assistantMessagePayload } from "../protocol/output/chat_completions";
import { piMessageToInteractionOutput } from "../providers/pi_output";
import { ROUTING_PREFIX_HASHES_MAX_COUNT } from "../platform/routing_contract";
import {
  extendInteractionChain,
  extendInteractionLooseChain,
  interactionLooseChain,
  interactionPrefixChain,
  interactionPrefixContext,
  interactionPrefixLookupHashes,
} from "./interaction_fingerprint";
import { interactionToChatCompletions } from "../protocol/output/chat_completions_request";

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

function interactionOutput(items: InteractionOutput["items"]): InteractionOutput {
  return {
    responseId: "resp_chat",
    createdAtMs: 1,
    source: OPENAI,
    items,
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

test("Claude Code system reminders keep their prefix when replayed as strings", () => {
  const first = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 4096,
    system: "You are Claude Code.",
    messages: [
      { role: "system", content: [{ type: "text", text: "Follow the repository instructions." }] },
      { role: "user", content: [{ type: "text", text: "First turn." }] },
    ],
  });
  const replay = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 4096,
    system: "You are Claude Code.",
    messages: [
      { role: "system", content: "Follow the repository instructions." },
      { role: "user", content: [{ type: "text", text: "First turn." }] },
      { role: "assistant", content: [{ type: "text", text: "First reply." }] },
      { role: "user", content: [{ type: "text", text: "Second turn." }] },
    ],
  });

  const firstChain = interactionPrefixChain("rtr_1", first, CLAUDE);
  const replayChain = interactionPrefixChain("rtr_1", replay, CLAUDE);
  expect(replayChain[0]).toBe(firstChain[0]);
});

test("Claude Code replay matches text returned by a Responses provider", () => {
  const first = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 4096,
    system: "You are Claude Code.",
    messages: [
      { role: "system", content: [{ type: "text", text: "Follow the repository instructions." }] },
      { role: "user", content: [{ type: "text", text: "First turn." }] },
    ],
  });
  const output = interactionOutput([{
    type: "message",
    id: "msg_1",
    role: "assistant",
    content: [{ type: "text", text: "First reply." }],
    contentShape: "parts",
    phase: "final_answer",
    source: OPENAI,
  }]);
  const firstChain = interactionPrefixChain("rtr_1", first, OPENAI);
  const extension = extendInteractionChain(firstChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "anthropic_messages",
  });
  const replay = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 4096,
    system: "You are Claude Code.",
    messages: [
      { role: "system", content: "Follow the repository instructions." },
      { role: "user", content: [{ type: "text", text: "First turn." }] },
      { role: "assistant", content: [{ type: "text", text: "First reply." }] },
      { role: "user", content: [{ type: "text", text: "Second turn." }] },
    ],
  });
  const replayChain = interactionPrefixChain("rtr_1", replay, OPENAI);

  expect(extension).toHaveLength(1);
  expect(replayChain[firstChain.length]).toBe(extension[0]);
});

test("Chat reasoning output extension matches the next client-carried turn", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Inspect this." }],
  });
  const output = interactionOutput([
    {
      type: "reasoning",
      summary: ["Use the tool."],
      content: [],
      source: OPENAI,
      continuation: {
        kind: "openai_reasoning",
        source: OPENAI,
        encryptedContent: "opaque-chat-reasoning",
      },
    },
    {
      type: "tool_call",
      callId: "call_1",
      kind: "function",
      name: "read_file",
      input: { path: "README.md" },
    },
  ]);
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });
  const assistant = assistantMessagePayload(output);
  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Inspect this." },
      assistant,
      { role: "tool", tool_call_id: "call_1", content: "contents" },
    ],
  });
  const nextChain = interactionPrefixChain("rtr_1", next, OPENAI);

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length]).toBe(extension[0]);
});

// Regression for prod conversation fragmentation: a Chat reply carrying
// reasoning must extend the chain to the exact hash the next request's input
// fingerprint computes from the client's echo — including when the client
// echoes the streamed reasoning text, whose whitespace joins differ from the
// aggregated response body ("\n\n" separators and a trailing "\n\n").
test("Chat reasoning reply extension matches a streamed-echo continuation", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Fix the failing test." }],
  });
  const output = interactionOutput([
    {
      type: "reasoning",
      summary: ["**Analyzing the failure**", "**Reproducing it locally**"],
      content: [],
      source: OPENAI,
    },
    {
      type: "tool_call",
      callId: "call_A|fc_B",
      kind: "function",
      name: "bash",
      input: '{"command":"bun test"}',
    },
  ]);
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });
  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Fix the failing test." },
      {
        role: "assistant",
        content: null,
        reasoning_content: "**Analyzing the failure**\n\n**Reproducing it locally**\n\n",
        tool_calls: [
          {
            id: "call_A|fc_B",
            type: "function",
            function: { name: "bash", arguments: '{"command":"bun test"}' },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_A|fc_B", content: "1 pass" },
    ],
  });
  const nextChain = interactionPrefixChain("rtr_1", next, OPENAI);
  const lookup = interactionPrefixLookupHashes("rtr_1", next);

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length]).toBe(extension[0]);
  expect(lookup).toContain(extension[0]);
});

// Some providers emit whitespace-only text alongside tool calls; clients that
// assemble the reply from stream deltas echo that content as null.
test("Chat whitespace-only reply content matches a null-content echo", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Run the linter." }],
  });
  const output = interactionOutput([
    {
      type: "reasoning",
      summary: ["Run it via the shell."],
      content: [],
      source: OPENAI,
    },
    {
      type: "message",
      role: "assistant",
      content: [{ type: "text", text: "\n\n" }],
      contentShape: "string",
      source: OPENAI,
    },
    {
      type: "tool_call",
      callId: "call_lint",
      kind: "function",
      name: "bash",
      input: '{"command":"bun lint"}',
    },
  ]);
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });
  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Run the linter." },
      {
        role: "assistant",
        content: null,
        reasoning_content: "Run it via the shell.",
        tool_calls: [
          {
            id: "call_lint",
            type: "function",
            function: { name: "bash", arguments: '{"command":"bun lint"}' },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_lint", content: "clean" },
    ],
  });
  const nextChain = interactionPrefixChain("rtr_1", next, OPENAI);

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length]).toBe(extension[0]);
});

// Anthropic-served Chat replies echo reasoning_details continuation envelopes
// next to the streamed reasoning text; the stored extension must match that
// echo shape too.
test("Chat reasoning reply extension matches an envelope-carrying echo", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Investigate the CI failure." }],
  });
  const output = interactionOutput([
    {
      type: "reasoning",
      summary: ["I need to inspect the logs."],
      content: [],
      source: CLAUDE,
      continuation: {
        kind: "anthropic_thinking",
        source: CLAUDE,
        thinking: "I need to inspect the logs.",
        signature: "native-signature",
      },
    },
    {
      type: "tool_call",
      callId: "toolu_logs",
      kind: "function",
      name: "bash",
      input: '{"command":"cat log"}',
    },
  ]);
  const initialChain = interactionPrefixChain("rtr_1", initial, CLAUDE);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, CLAUDE, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });
  const assistant = assistantMessagePayload(output);
  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Investigate the CI failure." },
      assistant,
      { role: "tool", tool_call_id: "toolu_logs", content: "error: boom" },
    ],
  });
  const nextChain = interactionPrefixChain("rtr_1", next, CLAUDE);
  const lookup = interactionPrefixLookupHashes("rtr_1", next);

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length]).toBe(extension[0]);
  expect(lookup).toContain(extension[0]);
});

test("Chat hosted-search output extension canonicalizes payload bytes like replay", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Find the release notes." }],
  });
  const output = interactionOutput([
    {
      type: "hosted_tool_call",
      id: "ws_1",
      tool: "web_search",
      providerType: "web_search_call",
      status: "completed",
      payload: {
        type: "web_search_call",
        status: "completed",
        id: "ws_1",
        action: { query: "Dari release notes", type: "search" },
      },
      source: OPENAI,
    },
  ]);
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });
  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Find the release notes." },
      assistantMessagePayload(output),
    ],
  });
  const nextChain = interactionPrefixChain("rtr_1", next, OPENAI);

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length]).toBe(extension[0]);
});

test("Chat hosted-search output extension omits a null provider status like replay", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Find the release notes." }],
  });
  const output = interactionOutput([
    {
      type: "hosted_tool_call",
      id: "ws_1",
      tool: "web_search",
      providerType: "web_search_call",
      payload: {
        type: "web_search_call",
        status: null,
        id: "ws_1",
        action: { query: "Dari release notes", type: "search" },
      },
      source: OPENAI,
    },
  ]);
  const initialChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });
  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Find the release notes." },
      assistantMessagePayload(output),
    ],
  });
  const nextChain = interactionPrefixChain("rtr_1", next, OPENAI);

  expect(extension).toHaveLength(1);
  expect(nextChain[initialChain.length]).toBe(extension[0]);
});

test("image detail stays aligned with Chat-shaped prefix hashes", () => {
  const withDetail = (detail: "low" | "high") => openAIResponsesToInteraction({
    model: "dari/routing",
    input: [{
      type: "message",
      role: "user",
      content: [{
        type: "input_image",
        image_url: "data:image/png;base64,aW1hZ2U=",
        detail,
      }],
    }],
  });
  const high = withDetail("high");
  const highChain = interactionPrefixChain("rtr_1", high, OPENAI);

  expect(highChain).toEqual(prefixChain("rtr_1", interactionToChatCompletions(high)));
  expect(highChain).not.toEqual(interactionPrefixChain("rtr_1", withDetail("low"), OPENAI));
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
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_responses",
  });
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
  const openAIChain = context.chainByModel.get("openai/gpt-5.5") ?? [];
  const itemIndexes = context.itemIndexByHashByModel.get("openai/gpt-5.5");
  expect(openAIChain.map((hash) => itemIndexes?.get(hash))).toEqual([0, 2, 3, 4]);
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

  const first = extendInteractionChain("a".repeat(64), output, OPENAI, {
    includeItemIds: true,
    sourceProtocol: "openai_responses",
  });
  expect(first).toHaveLength(2);
  expect(first).toEqual(extendInteractionChain("a".repeat(64), output, OPENAI, {
    includeItemIds: true,
    sourceProtocol: "openai_responses",
  }));
  expect(first).not.toEqual(extendInteractionChain("a".repeat(64), output, CLAUDE, {
    includeItemIds: true,
    sourceProtocol: "openai_responses",
  }));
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
  const extension = extendInteractionChain(initialChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_responses",
  });
  const next: InteractionRequest = {
    ...initial,
    items: [
      ...initial.items,
      ...[output.items[2], output.items[0], output.items[1]].map((item) =>
        item.type === "tool_call"
          ? { ...item, id: undefined, input: '{"cmd":"pwd","tty":true,"login":true}' }
          : item.type === "hosted_tool_call"
            ? item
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

// The loose tier exists for clients that drop reasoning from echoes (the
// official OpenAI SDK types have no reasoning_content field): the strict
// extension misses their next turn, the loose extension must not.
test("loose extension matches a Chat echo with reasoning stripped", () => {
  const initial = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{ role: "user", content: "Fix the failing test." }],
  });
  const output = interactionOutput([
    { type: "reasoning", summary: ["Reproduce, then fix."], content: [], source: OPENAI },
    {
      type: "tool_call",
      callId: "call_fix",
      kind: "function",
      name: "bash",
      input: '{"command":"bun test"}',
    },
  ]);
  const initialLoose = interactionLooseChain("rtr_1", initial);
  const looseExtension = extendInteractionLooseChain(
    initialLoose.at(-1) ?? "",
    output,
    "openai_chat",
  );
  const strictChain = interactionPrefixChain("rtr_1", initial, OPENAI);
  const strictExtension = extendInteractionChain(strictChain.at(-1) ?? "", output, OPENAI, {
    includeItemIds: false,
    sourceProtocol: "openai_chat",
  });

  const next = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Fix the failing test." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_fix",
            type: "function",
            function: { name: "bash", arguments: '{"command":"bun test"}' },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_fix", content: "1 fail" },
    ],
  });
  const lookup = interactionPrefixLookupHashes("rtr_1", next);

  expect(looseExtension).toHaveLength(1);
  expect(interactionLooseChain("rtr_1", next)[initialLoose.length]).toBe(looseExtension[0]);
  expect(lookup).toContain(looseExtension[0]);
  // The strict tier correctly misses — the provider-visible bytes changed.
  expect(lookup).not.toContain(strictExtension.at(-1));
});

// The loose chain must be identical whether or not the client echoed the
// reasoning field — that invariance is what makes it client-durable.
test("loose chains are invariant to echoed reasoning payloads", () => {
  const withReasoning = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Run it." },
      {
        role: "assistant",
        content: null,
        reasoning_content: "Shell it out.",
        tool_calls: [
          { id: "call_1", type: "function", function: { name: "bash", arguments: "{}" } },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "ok" },
    ],
  });
  const withoutReasoning = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Run it." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          { id: "call_1", type: "function", function: { name: "bash", arguments: "{}" } },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "ok" },
    ],
  });

  expect(interactionLooseChain("rtr_1", withReasoning)).toEqual(
    interactionLooseChain("rtr_1", withoutReasoning),
  );
});

// Responses clients that carry provider item ids (Codex's ItemIds feature)
// split on the strict tier at turn 2 — carriesItemIds is false on turn 1 —
// so the loose tier must ignore item ids entirely.
test("loose extension matches a Responses echo that carries item ids", () => {
  const initial = openAIResponsesToInteraction({
    model: "dari/routing",
    input: [{ role: "user", content: "Inspect this." }],
  });
  const output = interactionOutput([
    {
      type: "reasoning",
      id: "rs_new",
      summary: ["Look first."],
      content: [],
      source: OPENAI,
      continuation: { kind: "openai_reasoning", source: OPENAI, encryptedContent: "opaque-new" },
    },
    {
      type: "tool_call",
      id: "fc_new",
      callId: "call_new",
      kind: "function",
      name: "read_file",
      input: '{"path":"a.ts"}',
    },
  ]);
  const initialLoose = interactionLooseChain("rtr_1", initial);
  const looseExtension = extendInteractionLooseChain(
    initialLoose.at(-1) ?? "",
    output,
    "openai_responses",
  );

  const next = openAIResponsesToInteraction({
    model: "dari/routing",
    input: [
      { role: "user", content: "Inspect this." },
      {
        type: "reasoning",
        id: "rs_new",
        summary: [{ type: "summary_text", text: "Look first." }],
        encrypted_content: "dari-pcs-v1." + Buffer.from(JSON.stringify({
          v: 1,
          kind: "openai_reasoning",
          source: OPENAI,
          state: { encrypted_content: "opaque-new" },
        })).toString("base64url"),
      },
      {
        type: "function_call",
        id: "fc_new",
        call_id: "call_new",
        name: "read_file",
        arguments: '{"path":"a.ts"}',
      },
      { type: "function_call_output", call_id: "call_new", output: "contents" },
    ],
  });
  const lookup = interactionPrefixLookupHashes("rtr_1", next);

  expect(looseExtension.length).toBeGreaterThan(0);
  expect(lookup).toContain(looseExtension.at(-1) ?? "");
});

// Anthropic-protocol clients must echo thinking blocks for tool loops, but a
// non-compliant proxy that strips them should still keep its conversation.
test("loose extension matches an Anthropic echo with thinking stripped", () => {
  const initial = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 512,
    messages: [{ role: "user", content: "Check the log." }],
  });
  const output = interactionOutput([
    {
      type: "reasoning",
      summary: ["Read it via bash."],
      content: [],
      source: CLAUDE,
      continuation: {
        kind: "anthropic_thinking",
        source: CLAUDE,
        thinking: "Read it via bash.",
        signature: "sig-1",
      },
    },
    {
      type: "tool_call",
      callId: "toolu_log",
      kind: "function",
      name: "bash",
      input: '{"command":"cat log"}',
    },
  ]);
  const initialLoose = interactionLooseChain("rtr_1", initial);
  const looseExtension = extendInteractionLooseChain(
    initialLoose.at(-1) ?? "",
    output,
    "anthropic_messages",
  );

  const next = anthropicMessagesToInteraction({
    model: "dari/routing",
    max_tokens: 512,
    messages: [
      { role: "user", content: "Check the log." },
      {
        role: "assistant",
        content: [
          { type: "tool_use", id: "toolu_log", name: "bash", input: { command: "cat log" } },
        ],
      },
      {
        role: "user",
        content: [{ type: "tool_result", tool_use_id: "toolu_log", content: "error: boom" }],
      },
    ],
  });
  const lookup = interactionPrefixLookupHashes("rtr_1", next);

  expect(looseExtension.length).toBeGreaterThan(0);
  expect(lookup).toContain(looseExtension.at(-1) ?? "");
});

// Distinct seeds keep the tiers disjoint: a loose hash can never be mistaken
// for a strict hash in the shared lookup space.
test("loose and strict chains never share hashes", () => {
  const interaction = request();
  const strict = new Set([
    ...interactionPrefixChain("rtr_1", interaction, null),
    ...interactionPrefixChain("rtr_1", interaction, OPENAI),
  ]);
  for (const hash of interactionLooseChain("rtr_1", interaction)) {
    expect(strict.has(hash)).toBe(false);
  }
});

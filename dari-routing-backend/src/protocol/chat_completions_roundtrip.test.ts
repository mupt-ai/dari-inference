import { expect, test } from "bun:test";

import { optionsFingerprints, prefixChain } from "@mupt-ai/dari-router/policy-engine";
import { interactionPrefixChain } from "../context/interaction_fingerprint";
import type { ChatCompletionRequest } from "@mupt-ai/dari-router/policy-engine";
import { requiredCapabilitiesFor } from "../interaction/capabilities";
import { HttpError } from "../http/errors";
import { encodeProviderContinuationState } from "../interaction/provider_continuation_state";
import { chatCompletionsToInteraction } from "./input/chat_completions";
import { interactionToChatCompletions } from "./output/chat_completions_request";

const CLAUDE = { provider: "anthropic", api: "anthropic-messages", model: "claude-sonnet-4-6" };
const OPENAI = { provider: "openai", api: "openai-responses", model: "gpt-5.5" };

test("Chat requests round-trip through the interaction representation without changing provider-visible history", () => {
  const request: ChatCompletionRequest = {
    source_protocol: "openai_chat",
    model: "dari/routing",
    messages: [
      { role: "system", content: "Follow repository instructions." },
      {
        role: "user",
        content: [
          { type: "text", text: "Inspect this image." },
          { type: "image_url", image_url: { url: "data:image/png;base64,aGVsbG8=", detail: "high" } },
        ],
      },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_1",
            type: "function",
            function: { name: "read_file", arguments: "{ \"path\": \"src/a.ts\" }" },
          },
          {
            id: "call_2",
            type: "function",
            function: { name: "read_file", arguments: { path: "src/b.ts" } },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "first" },
      { role: "tool", tool_call_id: "call_2", content: [{ type: "text", text: "second" }] },
      { role: "assistant" },
    ],
    stream: true,
    prompt_cache_key: "thread-1",
    temperature: 0.3,
    top_p: 0.8,
    max_completion_tokens: 321,
    stop: ["END"],
    tools: [
      {
        type: "function",
        function: {
          name: "read_file",
          description: "Read one file.",
          parameters: { type: "object", properties: { path: { type: "string" } } },
          strict: true,
        },
      },
    ],
    tool_choice: { type: "function", function: { name: "read_file" } },
    response_format: {
      type: "json_schema",
      json_schema: { name: "result", schema: { type: "object" }, strict: true },
    },
    reasoning_effort: "high",
    metadata: { request_kind: "test" },
    user: "user-1",
  };

  const interaction = chatCompletionsToInteraction(request);
  const rebuilt = interactionToChatCompletions(interaction);

  expect(JSON.parse(JSON.stringify(rebuilt))).toEqual(request);
  expect(prefixChain("rtr_test", rebuilt)).toEqual(prefixChain("rtr_test", request));
  expect(optionsFingerprints(rebuilt)).toEqual(optionsFingerprints(request));
  expect(requiredCapabilitiesFor(interaction)).toEqual([
    "image_input",
    "structured_output",
  ]);
});

test("keeps late Codex reasoning on the assistant tool-call message", () => {
  const request = interactionToChatCompletions({
    sourceProtocol: "openai_responses",
    model: "dari/routing",
    items: [
      {
        type: "tool_call",
        callId: "call_1",
        kind: "function",
        name: "exec_command",
        input: { cmd: "pwd" },
      },
      {
        type: "reasoning",
        summary: ["Run the command."],
        content: [],
      },
      {
        type: "tool_result",
        callId: "call_1",
        kind: "function",
        output: "done",
        outputShape: "string",
      },
    ],
    tools: [],
    generation: {},
    stream: true,
  });

  expect(request.messages).toEqual([
    {
      role: "assistant",
      content: null,
      reasoning_content: "Run the command.",
      tool_calls: [
        {
          id: "call_1",
          type: "function",
          function: { name: "exec_command", arguments: { cmd: "pwd" } },
        },
      ],
    },
    { role: "tool", tool_call_id: "call_1", content: "done" },
  ]);
});

test("keeps hosted search history aligned with the interaction prefix chain", () => {
  const interaction = {
    sourceProtocol: "openai_responses" as const,
    model: "dari/routing",
    items: [
      {
        type: "message" as const,
        role: "user" as const,
        content: [{ type: "text" as const, text: "Find the release notes." }],
        contentShape: "parts" as const,
      },
      {
        type: "hosted_tool_call" as const,
        id: "ws_1",
        tool: "web_search" as const,
        providerType: "web_search_call" as const,
        status: "completed" as const,
        payload: {
          type: "web_search_call",
          id: "ws_1",
          status: "completed",
          action: { type: "search", query: "release notes" },
        },
      },
      {
        type: "message" as const,
        role: "assistant" as const,
        content: [{ type: "text" as const, text: "I found them." }],
        contentShape: "parts" as const,
      },
      {
        type: "message" as const,
        role: "user" as const,
        content: [{ type: "text" as const, text: "Summarize the changes." }],
        contentShape: "parts" as const,
      },
    ],
    tools: [],
    generation: {},
    stream: false,
  };

  const bridge = interactionToChatCompletions(interaction);
  expect(bridge.messages?.[1]).toEqual({
    role: "assistant",
    content: null,
    tool_calls: [{
      id: "ws_1",
      type: "function",
      function: {
        name: "web_search",
        arguments: interaction.items[1].payload,
      },
    }],
  });
  expect(prefixChain("rtr_1", bridge)).toEqual(
    interactionPrefixChain("rtr_1", interaction, OPENAI)
  );
  const replayed = chatCompletionsToInteraction(bridge);
  expect(replayed.items).toContainEqual(interaction.items[1]);
  expect(requiredCapabilitiesFor(replayed)).toContain("openai_hosted_web_search");
});

test("restores JSON-encoded hosted search from Chat response replay", () => {
  const payload = {
    type: "web_search_call",
    id: "ws_json",
    status: "completed",
    action: { type: "search", query: "Dari release notes" },
  };
  const replayed = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [{
      role: "assistant",
      content: "Found them.",
      tool_calls: [{
        id: "ws_json",
        type: "function",
        function: { name: "web_search", arguments: JSON.stringify(payload) },
      }],
    }],
  });

  expect(replayed.items).toContainEqual({
    type: "hosted_tool_call",
    id: "ws_json",
    tool: "web_search",
    providerType: "web_search_call",
    status: "completed",
    payload,
  });
  expect(requiredCapabilitiesFor(replayed)).toContain("openai_hosted_web_search");
});

test("uses unique reasoning detail ids when canonical reasoning outnumbers calls", () => {
  const request = interactionToChatCompletions({
    sourceProtocol: "openai_responses",
    model: "dari/routing",
    items: [
      {
        type: "reasoning",
        summary: ["First."],
        content: [],
        continuation: {
          kind: "anthropic_thinking",
          source: CLAUDE,
          thinking: "First.",
          signature: "signature-1",
        },
      },
      {
        type: "reasoning",
        summary: ["Second."],
        content: [],
        continuation: {
          kind: "anthropic_thinking",
          source: CLAUDE,
          thinking: "Second.",
          signature: "signature-2",
        },
      },
      { type: "tool_call", callId: "call_1", kind: "function", name: "read_file", input: {} },
    ],
    tools: [],
    generation: {},
    stream: false,
  });

  const ids = request.messages?.[0]?.reasoning_details?.map((detail) => detail.id);
  expect(ids).toEqual(["call_1", "reasoning_1"]);
});

test("assigns reasoning detail ids within each assistant turn", () => {
  const continuation = (thinking: string) => ({
    kind: "anthropic_thinking" as const,
    source: CLAUDE,
    thinking,
    signature: `${thinking}-signature`,
  });
  const request = interactionToChatCompletions({
    sourceProtocol: "openai_responses",
    model: "dari/routing",
    items: [
      { type: "reasoning", summary: ["First."], content: [], continuation: continuation("first") },
      { type: "message", role: "assistant", content: [{ type: "text", text: "Done." }], contentShape: "parts" },
      { type: "message", role: "user", content: [{ type: "text", text: "Continue." }], contentShape: "parts" },
      { type: "reasoning", summary: ["Second."], content: [], continuation: continuation("second") },
      { type: "tool_call", callId: "call_2", kind: "function", name: "read_file", input: {} },
    ],
    tools: [],
    generation: {},
    stream: false,
  });

  expect(request.messages?.[0]?.reasoning_details?.[0]?.id).toBe("reasoning_0");
  expect(request.messages?.[2]?.reasoning_details?.[0]?.id).toBe("call_2");
});

test("Chat ingress restores client-carried provider thinking state", () => {
  const data = encodeProviderContinuationState({
    kind: "anthropic_thinking",
    source: CLAUDE,
    thinking: "Use the tool.",
    signature: "native-signature",
  });
  const interaction = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Read the file." },
      {
        role: "assistant",
        content: null,
        reasoning_content: "Use the tool.",
        reasoning_details: [{ type: "reasoning.encrypted", id: "call_1", data }],
        tool_calls: [
          { id: "call_1", type: "function", function: { name: "read_file", arguments: "{\"path\":\"README.md\"}" } },
        ],
      },
      { role: "tool", tool_call_id: "call_1", content: "contents" },
    ],
  });

  expect(interaction.items).toMatchObject([
    { type: "message", role: "user" },
    {
      type: "reasoning",
      summary: ["Use the tool."],
      source: CLAUDE,
      continuation: {
        kind: "anthropic_thinking",
        source: CLAUDE,
        thinking: "Use the tool.",
        signature: "native-signature",
      },
    },
    { type: "message", role: "assistant" },
    { type: "tool_call", callId: "call_1" },
    { type: "tool_result", callId: "call_1" },
  ]);

  expect(interactionToChatCompletions(interaction).messages).toEqual([
    { role: "user", content: "Read the file." },
    {
      role: "assistant",
      content: null,
      reasoning_content: "Use the tool.",
      reasoning_details: [{ type: "reasoning.encrypted", id: "call_1", data }],
      tool_calls: [
        { id: "call_1", type: "function", function: { name: "read_file", arguments: "{\"path\":\"README.md\"}" } },
      ],
    },
    { role: "tool", tool_call_id: "call_1", content: "contents" },
  ]);
});

test("Chat ingress rejects raw reasoning state without provider provenance", () => {
  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{
        role: "assistant",
        content: null,
        reasoning_details: [{
          type: "reasoning.encrypted",
          id: "reasoning_0",
          data: "provider-native-ciphertext",
        }],
      }],
    })
  ).toThrow("must be a Dari provider continuation envelope");
});

test("Chat validation remains at the protocol boundary", () => {
  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: [{ type: "image_url", image_url: { url: "https://example.com/a.png" } }] }],
    })
  ).toThrow("use a base64 data URL");

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{
        role: "user",
        content: [{
          type: "image_url",
          image_url: { url: "data:image/png;base64,aGVsbG8=", detail: "ultra" },
        }],
      }],
    })
  ).toThrow("image_url.detail is not supported");
});

test("rejects Chat tool fields on incompatible message roles", () => {
  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{
        role: "user",
        content: "Run the tool.",
        tool_calls: [{ id: "call_1", type: "function", function: { name: "read_file", arguments: "{}" } }],
      }],
    })
  ).toThrow("tool_calls is only supported for assistant messages");

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "assistant", content: "Done.", tool_call_id: "call_1" }],
    })
  ).toThrow("tool_call_id is only supported for tool messages");

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "tool", content: "result" }],
    })
  ).toThrow("tool_call_id is required for tool messages");

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [
        { role: "tool", tool_call_id: "c".repeat(513), content: "result" },
      ],
    })
  ).toThrow("must not exceed 512 characters");

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [
        {
          role: "assistant",
          content: null,
          tool_calls: [
            {
              id: "c".repeat(513),
              type: "function",
              function: { name: "read_file", arguments: "{}" },
            },
          ],
        },
      ],
    })
  ).toThrow("no longer than 512 characters");
});

test("rejects tool messages without a preceding assistant tool call", () => {
  let caught: unknown;
  try {
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [
        { role: "assistant", content: "No tool call here." },
        { role: "tool", tool_call_id: "synthetic-0", content: "result" },
      ],
    });
  } catch (error) {
    caught = error;
  }
  expect(caught).toBeInstanceOf(HttpError);
  expect(caught).toMatchObject({
    status: 400,
    code: "invalid_request_error",
    param: "messages.1.tool_call_id",
    message: "messages[1].tool_call_id does not match any tool_call.id in the preceding assistant tool-call exchange.",
  });

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [
        {
          role: "assistant",
          content: null,
          tool_calls: [
            { id: "call_1", type: "function", function: { name: "read_file", arguments: "{}" } },
          ],
        },
        { role: "tool", tool_call_id: "call_1", content: "contents" },
      ],
    })
  ).not.toThrow();

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [
        {
          role: "assistant",
          content: null,
          tool_calls: [
            { id: "call_old", type: "function", function: { name: "read_file", arguments: "{}" } },
          ],
        },
        { role: "tool", tool_call_id: "call_old", content: "contents" },
        { role: "assistant", content: "Done." },
        { role: "tool", tool_call_id: "call_old", content: "replayed" },
      ],
    })
  ).toThrow(
    "tool_call_id does not match any tool_call.id in the preceding assistant tool-call exchange",
  );
});

test("Chat ingress flattens tool_reference blocks in tool-result content", () => {
  const interaction = chatCompletionsToInteraction({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Find the right tool." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          { id: "call_1", type: "function", function: { name: "search_tools", arguments: "{}" } },
        ],
      },
      {
        role: "tool",
        tool_call_id: "call_1",
        content: [
          { type: "text", text: "Matched 2 tools." },
          { type: "tool_reference", tool_name: "repo_alpha" },
          { type: "tool_reference", tool_name: "repo_beta" },
        ],
      },
    ],
  });

  const toolResult = interaction.items.at(-1);
  expect(toolResult).toMatchObject({
    type: "tool_result",
    callId: "call_1",
    output: [
      { type: "text", text: "Matched 2 tools." },
      { type: "text", text: "Referenced tool: repo_alpha" },
      { type: "text", text: "Referenced tool: repo_beta" },
    ],
  });

  expect(interactionToChatCompletions(interaction).messages?.at(-1)).toEqual({
    role: "tool",
    tool_call_id: "call_1",
    content: [
      { type: "text", text: "Matched 2 tools." },
      { type: "text", text: "Referenced tool: repo_alpha" },
      { type: "text", text: "Referenced tool: repo_beta" },
    ],
  });
});

test("rejects malformed and misplaced Chat tool_reference blocks", () => {
  for (const toolName of [undefined, "", 42, null]) {
    expect(() =>
      chatCompletionsToInteraction({
        model: "dari/routing",
        messages: [{
          role: "tool",
          tool_call_id: "call_1",
          content: [{ type: "tool_reference", ...(toolName === undefined ? {} : { tool_name: toolName }) }],
        }],
      })
    ).toThrow("tool_name must be a non-empty string");
  }

  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{
        role: "user",
        content: [{ type: "tool_reference", tool_name: "repo_alpha" }],
      }],
    })
  ).toThrow("tool_reference blocks are only supported on tool messages");
});

test("rejects non-boolean Chat function strict mode", () => {
  expect(() =>
    chatCompletionsToInteraction({
      model: "dari/routing",
      messages: [{ role: "user", content: "Run the tool." }],
      tools: [{
        type: "function",
        function: { name: "read_file", strict: "true" },
      }],
    })
  ).toThrow("function.strict must be a boolean");
});

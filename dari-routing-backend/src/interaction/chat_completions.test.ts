import { expect, test } from "bun:test";

import { optionsFingerprints, prefixChain } from "../context/fingerprint";
import type { ChatCompletionRequest } from "../types";
import { requiredCapabilitiesFor } from "./capabilities";
import { chatCompletionsToInteraction, interactionToChatCompletions } from "./chat_completions";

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
          { type: "image_url", image_url: { url: "data:image/png;base64,aGVsbG8=" } },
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
    routing: { instructions: "Prefer the stronger model." },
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
      content: "Run the command.",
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
          image_url: { url: "data:image/png;base64,aGVsbG8=", detail: "high" },
        }],
      }],
    })
  ).toThrow("image_url.detail must be omitted or 'auto'");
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

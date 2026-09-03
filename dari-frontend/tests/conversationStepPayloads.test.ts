import { expect, test } from "bun:test";

import { loadConversationStepPayloads } from "../src/routes/observability/conversationStepPayloads";

test("keeps the response visible when the retained request cannot be loaded", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: "/response",
    requestFormat: "chat_projection_v1",
    responseFormat: "openai_chat",
    signal: new AbortController().signal,
    loadPayload: async (url) => {
      if (url === "/request") throw new Error("Request object is unavailable");
      return {
        choices: [
          {
            message: {
              content: "The response still loaded.",
            },
          },
        ],
      };
    },
  });

  expect(payloads.request.value).toBeNull();
  expect(payloads.request.error).toBe("Request object is unavailable");
  expect(payloads.response.error).toBeNull();
  expect(payloads.response.value?.text).toBe("The response still loaded.");
});

test("keeps the request visible when the retained response cannot be loaded", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: "/response",
    requestFormat: "chat_projection_v1",
    responseFormat: "openai_chat",
    signal: new AbortController().signal,
    loadPayload: async (url) => {
      if (url === "/response") throw new Error("Response object is unavailable");
      return {
        messages: [{ role: "user", content: "The request still loaded." }],
      };
    },
  });

  expect(payloads.request.error).toBeNull();
  expect(payloads.request.value?.[0]?.text).toBe("The request still loaded.");
  expect(payloads.response.value).toBeNull();
  expect(payloads.response.error).toBe("Response object is unavailable");
});

test("ignores trailing system metadata after the latest user input", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "chat_projection_v1",
    responseFormat: "anthropic_messages",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      messages: [
        { role: "system", content: "Claude Code system prompt" },
        { role: "user", content: "Use Bash exactly once." },
        { role: "system", content: "Loaded skills and agent metadata" },
      ],
    }),
  });

  expect(payloads.request.value).toEqual([{
    role: "user",
    text: "Use Bash exactly once.",
    toolCallId: null,
  }]);
});

test("prefers a tool result over trailing system metadata", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "chat_projection_v1",
    responseFormat: "openai_responses",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      messages: [
        { role: "user", content: "Read the file." },
        {
          role: "tool",
          content: "File contents",
          tool_call_id: "call_123",
        },
        { role: "system", content: "Runtime metadata" },
      ],
    }),
  });

  expect(payloads.request.value).toEqual([{
    role: "tool",
    text: "File contents",
    toolCallId: "call_123",
  }]);
});

test("reads typed Responses messages and tool calls without treating reasoning as text", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: "/response",
    requestFormat: "chat_projection_v1",
    responseFormat: "openai_responses",
    signal: new AbortController().signal,
    loadPayload: async (url) =>
      url === "/request"
        ? { messages: [{ role: "tool", content: "normalized result" }] }
        : {
            object: "response",
            output: [
              {
                type: "reasoning",
                summary: [{ type: "summary_text", text: "private reasoning" }],
              },
              {
                type: "message",
                content: [
                  { type: "output_text", text: "I will inspect the file." },
                  { type: "refusal", refusal: "I cannot expose that secret." },
                ],
              },
              {
                type: "function_call",
                id: "fc_1",
                call_id: "call_1",
                name: "read_file",
                arguments: '{"path":"README.md"}',
              },
              {
                type: "custom_tool_call",
                call_id: "call_2",
                name: "apply_patch",
                input: "*** Begin Patch",
              },
            ],
          },
  });

  expect(payloads.request.value).toEqual([{
    role: "tool",
    text: "normalized result",
    toolCallId: null,
  }]);
  expect(payloads.response.value).toEqual({
    text: "I will inspect the file.\nI cannot expose that secret.",
    toolCalls: [
      {
        id: "call_1",
        name: "read_file",
        arguments: '{"path":"README.md"}',
      },
      {
        id: "call_2",
        name: "apply_patch",
        arguments: "*** Begin Patch",
      },
    ],
  });
});

test("reads Anthropic text and tool-use blocks without exposing thinking blocks", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: null,
    responseUrl: "/response",
    requestFormat: null,
    responseFormat: "anthropic_messages",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      type: "message",
      content: [
        { type: "thinking", thinking: "private reasoning", signature: "sig" },
        { type: "text", text: "I will run the command." },
        {
          type: "tool_use",
          id: "toolu_1",
          name: "Bash",
          input: { command: "git status" },
        },
      ],
    }),
  });

  expect(payloads.response.value).toEqual({
    text: "I will run the command.",
    toolCalls: [
      {
        id: "toolu_1",
        name: "Bash",
        arguments: '{"command":"git status"}',
      },
    ],
  });
});

test("reads Interaction request image parts without exposing reasoning", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "interaction_request_v1",
    responseFormat: "openai_responses",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      sourceProtocol: "openai_responses",
      items: [
        {
          type: "reasoning",
          summary: ["private reasoning"],
          content: [],
          continuation: { encryptedContent: "opaque" },
        },
        {
          type: "message",
          role: "user",
          content: [
            { type: "text", text: "Inspect this." },
            { type: "image", url: "data:image/png;base64,AA==" },
          ],
          contentShape: "parts",
        },
      ],
    }),
  });

  expect(payloads.request.value).toEqual([{
    role: "user",
    text: "Inspect this.\n[Image]",
    toolCallId: null,
  }]);
});

test("does not render reasoning or tool calls as retained request input", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "interaction_request_v1",
    responseFormat: "openai_responses",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      sourceProtocol: "openai_responses",
      items: [
        {
          type: "reasoning",
          summary: ["private reasoning"],
          content: ["private reasoning content"],
          continuation: { encryptedContent: "opaque" },
        },
        {
          type: "tool_call",
          callId: "call_1",
          kind: "function",
          name: "Read",
          input: { path: "secret.txt" },
        },
      ],
    }),
  });

  expect(payloads.request.value).toBeNull();
});

test("reads Interaction tool results with their correlation IDs", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "interaction_request_v1",
    responseFormat: "anthropic_messages",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      sourceProtocol: "anthropic_messages",
      items: [
        {
          type: "message",
          role: "user",
          content: [{ type: "text", text: "Read the file." }],
          contentShape: "string",
        },
        {
          type: "tool_result",
          callId: "call_1",
          kind: "function",
          output: [{ type: "text", text: "contents" }],
          outputShape: "parts",
        },
      ],
    }),
  });

  expect(payloads.request.value).toEqual([{
    role: "tool",
    text: "contents",
    toolCallId: "call_1",
  }]);
});

test("reads every tool result in the latest Chat projection batch", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "chat_projection_v1",
    responseFormat: "openai_chat",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      messages: [
        { role: "tool", content: "old result", tool_call_id: "call_old" },
        { role: "assistant", content: "Starting another batch." },
        { role: "tool", content: "first result", tool_call_id: "call_1" },
        { role: "tool", content: "second result", tool_call_id: "call_2" },
        { role: "system", content: "Runtime metadata" },
      ],
    }),
  });

  expect(payloads.request.value).toEqual([
    { role: "tool", text: "first result", toolCallId: "call_1" },
    { role: "tool", text: "second result", toolCallId: "call_2" },
  ]);
});

test("reads every tool result in the latest Interaction request batch", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: null,
    requestFormat: "interaction_request_v1",
    responseFormat: "anthropic_messages",
    signal: new AbortController().signal,
    loadPayload: async () => ({
      sourceProtocol: "anthropic_messages",
      items: [
        {
          type: "tool_result",
          callId: "call_old",
          output: [{ type: "text", text: "old result" }],
        },
        { type: "message", role: "assistant", content: [] },
        {
          type: "tool_result",
          callId: "call_1",
          output: [{ type: "text", text: "first result" }],
        },
        {
          type: "tool_result",
          callId: "call_2",
          output: [{ type: "text", text: "second result" }],
        },
        { type: "reasoning", summary: [], content: [] },
      ],
    }),
  });

  expect(payloads.request.value).toEqual([
    { role: "tool", text: "first result", toolCallId: "call_1" },
    { role: "tool", text: "second result", toolCallId: "call_2" },
  ]);
});

import { expect, test } from "bun:test";

import { postChat, testState } from "./server_test_fixture";

const tools = [
  {
    type: "function",
    function: {
      name: "read_file",
      description: "Read a file.",
      parameters: {
        type: "object",
        properties: { path: { type: "string" } },
        required: ["path"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "list_files",
      description: "List files.",
      parameters: { type: "object", properties: {} },
    },
  },
];

test("classifies a new user message after a completed tool loop as user-initiated", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Read the file." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_read_history",
            type: "function",
            function: { name: "read_file", arguments: '{"path":"README.md"}' },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_read_history", content: "contents" },
      { role: "assistant", content: "The file is readable." },
      { role: "user", content: "Now summarize it." },
    ],
    tools,
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "openai_chat",
    request_kind: "user_message",
    tool_skill_events: [],
  });
});

test("classifies parallel tool results as one tool continuation without replaying historical calls", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Inspect both inputs." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_read_parallel",
            type: "function",
            function: { name: "read_file", arguments: '{"path":"README.md"}' },
          },
          {
            id: "call_list_parallel",
            type: "function",
            function: { name: "list_files", arguments: "{}" },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_read_parallel", content: "contents" },
      { role: "tool", tool_call_id: "call_list_parallel", content: "README.md" },
    ],
    tools,
    parallel_tool_calls: true,
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "openai_chat",
    request_kind: "tool_continuation",
    tool_skill_events: [],
  });
});

test("records a new tool call emitted by a tool continuation", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_continuation_tool",
    usage: { input: 8, output: 4, totalTokens: 12 },
    content: [
      {
        type: "toolCall",
        id: "call_list_next",
        name: "list_files",
        arguments: {},
      },
    ],
  };

  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Inspect the repository." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_read_first",
            type: "function",
            function: { name: "read_file", arguments: '{"path":"README.md"}' },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_read_first", content: "contents" },
    ],
    tools,
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    request_kind: "tool_continuation",
    tool_skill_events: [
      {
        event_type: "tool_call",
        tool_call_id: "call_list_next",
        capability_id: "list_files",
        observed_name: "list_files",
        evidence_source: "model_tool_call",
        ordinal: 0,
      },
    ],
  });
});

test("classifies assistant-seeded requests as other", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "assistant", content: "Continue this draft:" }],
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].request_kind).toBe("other");
});

test("records each non-streaming mixed-output tool call once and preserves output order", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_parallel_tools",
    usage: { input: 8, output: 4, totalTokens: 12 },
    content: [
      { type: "text", text: "I need two inputs." },
      {
        type: "toolCall",
        id: "call_read_output",
        name: "read_file",
        arguments: { path: "README.md" },
      },
      {
        type: "toolCall",
        id: "call_list_output",
        name: "list_files",
        arguments: {},
      },
    ],
  };

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "Inspect the repository." }],
    tools,
    parallel_tool_calls: true,
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    request_kind: "user_message",
    tool_skill_events: [
      {
        event_type: "tool_call",
        tool_call_id: "call_read_output",
        capability_id: "read_file",
        observed_name: "read_file",
        skill_version: null,
        evidence_source: "model_tool_call",
        ordinal: 1,
      },
      {
        event_type: "tool_call",
        tool_call_id: "call_list_output",
        capability_id: "list_files",
        observed_name: "list_files",
        skill_version: null,
        evidence_source: "model_tool_call",
        ordinal: 2,
      },
    ],
  });
});

test("records streaming mixed-output tool calls after the terminal provider message", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "I need two inputs." };
      yield {
        type: "toolcall_end",
        contentIndex: 1,
        toolCall: {
          id: "call_read_stream",
          name: "read_file",
          arguments: { path: "README.md" },
        },
      };
      yield {
        type: "toolcall_end",
        contentIndex: 2,
        toolCall: {
          id: "call_list_stream",
          name: "list_files",
          arguments: {},
        },
      };
      yield {
        type: "done",
        message: {
          stopReason: "toolUse",
          responseId: "resp_stream_tools",
          usage: { input: 8, output: 4, totalTokens: 12 },
          content: [
            { type: "text", text: "I need two inputs." },
            {
              type: "toolCall",
              id: "call_read_stream",
              name: "read_file",
              arguments: { path: "README.md" },
            },
            {
              type: "toolCall",
              id: "call_list_stream",
              name: "list_files",
              arguments: {},
            },
          ],
        },
      };
    })();

  const response = await postChat({
    model: "dari/routing",
    stream: true,
    messages: [{ role: "user", content: "Inspect the repository." }],
    tools,
    parallel_tool_calls: true,
  });

  expect(response.status).toBe(200);
  const body = await response.text();
  expect(body).toContain('"name":"read_file"');
  expect(body).toContain('"name":"list_files"');
  await Bun.sleep(0);

  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "completed",
    request_kind: "user_message",
    tool_skill_events: [
      { tool_call_id: "call_read_stream", capability_id: "read_file", ordinal: 1 },
      { tool_call_id: "call_list_stream", capability_id: "list_files", ordinal: 2 },
    ],
  });
});

test("does not report a partial streaming tool call when the provider stream fails", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield {
        type: "toolcall_end",
        contentIndex: 0,
        toolCall: {
          id: "call_partial_stream",
          name: "read_file",
          arguments: { path: "README.md" },
        },
      };
      yield { type: "error", errorMessage: "provider failed before completion" };
    })();

  const response = await postChat({
    model: "dari/routing",
    stream: true,
    messages: [{ role: "user", content: "Read the file." }],
    tools,
  });
  await response.text();
  await Bun.sleep(0);

  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    request_kind: "user_message",
    tool_skill_events: [],
  });
});

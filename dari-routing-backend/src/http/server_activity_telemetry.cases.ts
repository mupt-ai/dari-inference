import { optionsFingerprints, prefixChain } from "@mupt-ai/dari-router/policy-engine";
import { expect, test } from "bun:test";

import {
  postAnthropic,
  postChat,
  routerBase,
  routerFetchMock,
  testState,
} from "./server_test_fixture";
import { drainBackgroundTelemetry } from "../telemetry/background";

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

test("generates and reports a title only for a new retained conversation", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Inspect the routing cache implementation." },
      { role: "assistant", content: "I will inspect the relevant files." },
      { role: "user", content: "Focus on switch-back cache behavior." },
    ],
  });
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.titleRequests).toHaveLength(1);
  const titlePrompt = JSON.stringify(testState.titleRequests[0].messages ?? null);
  expect(titlePrompt).toContain("Inspect the routing cache implementation.");
  expect(titlePrompt).toContain("Focus on switch-back cache behavior.");
  expect(testState.titleUpdates).toEqual([
    { requestId: "rreq_test", title: "Inspect Repository Files" },
  ]);
  expect(testState.titleEligibilityRequests).toEqual([
    { requestId: "rreq_test", trigger: "user_turn" },
  ]);
});

test("generates a title only on the first turn of a harness conversation", async () => {
  const sessionId = "019fa509-bb20-78f3-8a4b-10d77a30dbab";
  const first = await postChat(
    {
      model: "dari/routing",
      messages: [{ role: "user", content: "Debug missing conversation titles." }],
    },
    { "x-session-affinity": sessionId },
  );
  await drainBackgroundTelemetry();

  expect(first.status).toBe(200);
  const firstBody = await first.json();
  expect(firstBody.dari_routing.conversation_id).toMatch(/^hconv_[0-9a-f]{58}$/);
  expect(testState.titleRequests).toHaveLength(1);
  expect(testState.titleUpdates).toEqual([
    { requestId: "rreq_test", title: "Inspect Repository Files" },
  ]);

  const stored = testState.prefixStatePayloads[0].prefix_entry as Record<string, unknown>;
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      evals: [],
      prefix_hits: [{
        hash: stored.prefix_hash,
        loose_hash: stored.loose_prefix_hash,
        conversation_id: stored.conversation_id,
        model: stored.model,
        next_model: stored.next_model,
        next_reasoning_effort: stored.next_reasoning_effort,
        message_depth: stored.message_depth,
        block_depth: stored.block_depth,
        prompt_tokens: stored.prompt_tokens,
        input_tokens: stored.input_tokens,
        cache_read_tokens: stored.cache_read_tokens,
        cache_write_tokens: stored.cache_write_tokens,
        tool_choice_fp: stored.tool_choice_fp,
        response_format_fp: stored.response_format_fp,
        reasoning_bucket: stored.reasoning_bucket,
        reason: stored.reason,
        updated_at: new Date().toISOString(),
      }],
    },
  });
  testState.titleEligibilityResponse = { generation: null };
  const second = await postChat(
    {
      model: "dari/routing",
      messages: [
        { role: "user", content: "Debug missing conversation titles." },
        { role: "assistant", content: "hello" },
        { role: "user", content: "Now verify later turns." },
      ],
    },
    { "x-session-affinity": sessionId },
  );
  await drainBackgroundTelemetry();

  expect(second.status).toBe(200);
  expect((await second.json()).dari_routing.conversation_id).toBe(
    firstBody.dari_routing.conversation_id,
  );
  expect(testState.titleRequests).toHaveLength(1);
  expect(testState.titleUpdates).toHaveLength(1);
});

test("retries a missing title for a recovered conversation but never under ZDR", async () => {
  const recovered = {
    model: "dari/routing",
    messages: [
      { role: "user", content: "Existing request" },
      { role: "assistant", content: "Existing response" },
      { role: "user", content: "Continue" },
    ],
  };
  const chain = prefixChain("rtr_managed", recovered);
  const fingerprints = optionsFingerprints(recovered);
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      prefix_hits: [
        {
          hash: chain[1],
          conversation_id: "conversation-existing",
          model: "openai/gpt-4.1-mini",
          message_depth: 2,
          block_depth: 2,
          prompt_tokens: 100,
          input_tokens: 100,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          tool_choice_fp: fingerprints.tool_choice_fp,
          response_format_fp: fingerprints.response_format_fp,
          reasoning_bucket: null,
          reason: null,
          updated_at: new Date().toISOString(),
        },
      ],
    },
  });
  expect((await postChat(recovered)).status).toBe(200);
  await drainBackgroundTelemetry();
  expect(testState.titleRequests).toHaveLength(1);
  expect(testState.titleUpdates).toHaveLength(1);

  globalThis.fetch = routerFetchMock({
    resolveResponse: { ...routerBase, zdr: true, prefix_hits: [] },
  });
  expect(
    (
      await postChat({
        model: "dari/routing",
        messages: [{ role: "user", content: "New private request" }],
      })
    ).status,
  ).toBe(200);
  await drainBackgroundTelemetry();
  expect(testState.titleRequests).toHaveLength(1);
  expect(testState.titleUpdates).toHaveLength(1);
});

test("a title persistence failure does not affect the routed response", async () => {
  testState.titleUpdateStatus = 503;

  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "Retry this title on a later request." }],
  });
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.titleRequests).toHaveLength(1);
  expect(testState.titleUpdates).toEqual([
    { requestId: "rreq_test", title: "Inspect Repository Files" },
  ]);
});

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
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "openai_chat",
    request_kind: "user_message",
    tool_skill_events: [],
    tool_result_observations: [],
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
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "openai_chat",
    request_kind: "tool_continuation",
    tool_skill_events: [],
  });
  const observations = testState.ingestPayloads[0]
    .tool_result_observations as Array<Record<string, unknown>>;
  expect(observations).toEqual([
    {
      tool_call_id: "call_read_parallel",
      exchange_context_hash: expect.any(String),
      ordinal: 4,
    },
    {
      tool_call_id: "call_list_parallel",
      exchange_context_hash: expect.any(String),
      ordinal: 5,
    },
  ]);
  expect(observations[1].exchange_context_hash).toBe(
    observations[0].exchange_context_hash
  );
});

test("classifies a Claude Code user turn before a trailing system reminder", async () => {
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 128,
    messages: [
      { role: "user", content: "Inspect the repository." },
      {
        role: "system",
        content: "The task list has changed. Do not mention this reminder.",
      },
    ],
  });
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "anthropic_messages",
    request_kind: "user_message",
  });
});

test("classifies a Claude Code tool result before a trailing system reminder", async () => {
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 128,
    messages: [
      { role: "user", content: "Read README." },
      {
        role: "assistant",
        content: [
          {
            type: "tool_use",
            id: "toolu_read",
            name: "Read",
            input: { file_path: "README.md" },
          },
        ],
      },
      {
        role: "user",
        content: [
          {
            type: "tool_result",
            tool_use_id: "toolu_read",
            content: "README contents",
          },
        ],
      },
      {
        role: "system",
        content: "The task list has changed. Do not mention this reminder.",
      },
    ],
  });
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "anthropic_messages",
    request_kind: "tool_continuation",
  });
});

test("correlates a Chat tool result with the preceding emitted call context", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_call_read",
    usage: { input: 5, output: 2, totalTokens: 7 },
    content: [
      {
        type: "toolCall",
        id: "call_read_round_trip",
        name: "read_file",
        arguments: { path: "README.md" },
      },
    ],
  };
  const first = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "Read README." }],
    tools,
  });
  await drainBackgroundTelemetry();
  expect(first.status).toBe(200);
  const emitted = testState.ingestPayloads[0].tool_skill_events as Array<
    Record<string, unknown>
  >;

  testState.completionResponseOverride = {
    stopReason: "stop",
    timestamp: 1_700_000_000_001,
    responseId: "resp_after_read",
    usage: { input: 7, output: 2, totalTokens: 9 },
    content: [{ type: "text", text: "README is readable." }],
  };
  const second = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: "Read README." },
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_read_round_trip",
            type: "function",
            function: {
              name: "read_file",
              arguments: '{"path":"README.md"}',
            },
          },
        ],
      },
      {
        role: "tool",
        tool_call_id: "call_read_round_trip",
        content: "contents",
      },
    ],
    tools,
  });
  await drainBackgroundTelemetry();

  expect(second.status).toBe(200);
  const observed = testState.ingestPayloads[1]
    .tool_result_observations as Array<Record<string, unknown>>;
  expect(observed).toEqual([
    {
      tool_call_id: "call_read_round_trip",
      exchange_context_hash: emitted[0].exchange_context_hash,
      ordinal: 3,
    },
  ]);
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
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    request_kind: "tool_continuation",
    tool_result_observations: [
      {
        tool_call_id: "call_read_first",
        exchange_context_hash: expect.any(String),
        ordinal: 3,
      },
    ],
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
  await drainBackgroundTelemetry();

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
  await drainBackgroundTelemetry();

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
  await drainBackgroundTelemetry();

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
  await drainBackgroundTelemetry();

  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    status: "provider_error",
    request_kind: "user_message",
    tool_skill_events: [],
  });
});

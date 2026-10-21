import { expect, test } from "bun:test";

import { drainBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import {
  postAnthropic,
  sseEvents,
  testState,
} from "./server_test_fixture";
import {
  CLAUDE_CODE_CLIENT_HEADERS,
  routeToClaude,
} from "./server_anthropic_test_support";

function claudeCodeMetadata(sessionId: string) {
  return {
    user_id: JSON.stringify({
      device_id: "device-shared-across-conversations",
      account_uuid: "",
      session_id: sessionId,
    }),
  };
}

test("Claude Code parallel tool results correlate across the Anthropic client round-trip", async () => {
  routeToClaude();
  const sessionId = "9a1f87cb-cb40-4ff7-9647-2dc1430b5327";
  const headers = {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": sessionId,
  };
  const metadata = claudeCodeMetadata(sessionId);
  const tools = [
    { name: "read_file", input_schema: { type: "object" } },
    { name: "list_files", input_schema: { type: "object" } },
  ];
  testState.completionResponseOverride = {
    responseId: "provider_parallel_tools",
    timestamp: 1_700_000_000_000,
    stopReason: "toolUse",
    usage: { input: 12, output: 6, totalTokens: 18 },
    content: [
      { type: "text", text: "I will inspect " },
      { type: "text", text: "both paths." },
      {
        type: "toolCall",
        id: "toolu_read_parallel",
        name: "read_file",
        arguments: { path: "README.md" },
      },
      {
        type: "toolCall",
        id: "toolu_list_parallel",
        name: "list_files",
        arguments: { path: "." },
      },
    ],
  };

  const first = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 256,
      metadata,
      tools,
      messages: [{ role: "user", content: "Inspect both paths." }],
    },
    headers,
  );
  expect(first.status).toBe(200);
  const firstBody = await first.json() as Record<string, unknown>;
  await drainBackgroundTelemetry();
  const emitted = testState.ingestPayloads[0]?.tool_skill_events as Array<{
    tool_call_id: string;
    exchange_context_hash: string;
  }>;
  expect(emitted.map((event) => event.tool_call_id)).toEqual([
    "toolu_read_parallel",
    "toolu_list_parallel",
  ]);
  expect(emitted[0]?.exchange_context_hash).toBeString();
  expect(emitted[1]?.exchange_context_hash).toBe(
    emitted[0]?.exchange_context_hash,
  );

  testState.completionResponseOverride = {
    responseId: "provider_after_parallel_tools",
    timestamp: 1_700_000_001_000,
    stopReason: "stop",
    usage: { input: 18, output: 2, totalTokens: 20 },
    content: [{ type: "text", text: "Done." }],
  };
  const second = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 256,
      metadata,
      tools,
      messages: [
        { role: "user", content: "Inspect both paths." },
        { role: "assistant", content: firstBody.content },
        {
          role: "user",
          content: [
            {
              type: "text",
              text: "<system-reminder>Tool results follow.</system-reminder>",
            },
            {
              type: "tool_result",
              tool_use_id: "toolu_read_parallel",
              content: "README contents",
            },
            {
              type: "tool_result",
              tool_use_id: "toolu_list_parallel",
              content: "README.md",
            },
            {
              type: "text",
              text: "<system-reminder>Continue the current task.</system-reminder>",
            },
          ],
        },
      ],
    },
    headers,
  );
  expect(second.status).toBe(200);
  await drainBackgroundTelemetry();

  expect(testState.ingestPayloads).toHaveLength(2);
  expect(testState.ingestPayloads[1]).toMatchObject({
    source_protocol: "anthropic_messages",
    request_kind: "tool_continuation",
    tool_result_observations: [
      {
        tool_call_id: "toolu_read_parallel",
        exchange_context_hash: emitted[0]?.exchange_context_hash,
        ordinal: 5,
      },
      {
        tool_call_id: "toolu_list_parallel",
        exchange_context_hash: emitted[0]?.exchange_context_hash,
        ordinal: 6,
      },
    ],
  });
});

test("Anthropic Messages streaming correlates a terminal tool call with its result", async () => {
  routeToClaude();
  const tool = {
    type: "toolCall",
    id: "toolu_stream_read",
    name: "read_file",
    arguments: { path: "README.md" },
  };
  const terminal = {
    responseId: "provider_tool_message",
    timestamp: 1_700_000_000_000,
    stopReason: "toolUse",
    usage: { input: 8, output: 3, totalTokens: 11 },
    content: [{ type: "text", text: "Reading." }, tool],
  };
  testState.streamEvents = () => asyncEvents([
    { type: "text_start", contentIndex: 0, partial: terminal },
    { type: "text_delta", contentIndex: 0, delta: "Reading.", partial: terminal },
    { type: "text_end", contentIndex: 0, partial: terminal },
    {
      type: "toolcall_start",
      contentIndex: 1,
      toolCallId: tool.id,
      toolName: tool.name,
      partial: terminal,
    },
    { type: "toolcall_end", contentIndex: 1, toolCall: tool, partial: terminal },
    { type: "done", message: terminal },
  ]);

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 256,
    stream: true,
    tools: [{ name: "read_file", input_schema: { type: "object" } }],
    messages: [{ role: "user", content: "Read README." }],
  });

  expect(response.status).toBe(200);
  const events = sseEvents(await response.text());
  expect(
    events.filter((event) => event.data.type === "content_block_start"),
  ).toHaveLength(2);
  await drainBackgroundTelemetry();
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "anthropic_messages",
    status: "completed",
    tool_skill_events: [
      {
        event_type: "tool_call",
        tool_call_id: "toolu_stream_read",
        capability_id: "read_file",
        observed_name: "read_file",
        evidence_source: "model_tool_call",
        ordinal: 1,
      },
    ],
  });
  const emitted = testState.ingestPayloads[0]?.tool_skill_events as Array<{
    exchange_context_hash: string;
  }>;

  testState.completionResponseOverride = {
    responseId: "provider_after_stream_tool",
    timestamp: 1_700_000_001_000,
    stopReason: "stop",
    usage: { input: 11, output: 2, totalTokens: 13 },
    content: [{ type: "text", text: "README is readable." }],
  };
  const continuation = await postAnthropic({
    model: "dari/routing",
    max_tokens: 256,
    tools: [{ name: "read_file", input_schema: { type: "object" } }],
    messages: [
      { role: "user", content: "Read README." },
      {
        role: "assistant",
        content: [
          { type: "text", text: "Reading." },
          {
            type: "tool_use",
            id: "toolu_stream_read",
            name: "read_file",
            input: { path: "README.md" },
          },
        ],
      },
      {
        role: "user",
        content: [{
          type: "tool_result",
          tool_use_id: "toolu_stream_read",
          content: "README contents",
        }],
      },
    ],
  });
  expect(continuation.status).toBe(200);
  await drainBackgroundTelemetry();

  expect(testState.ingestPayloads).toHaveLength(2);
  expect(testState.ingestPayloads[1]?.tool_result_observations).toEqual([
    {
      tool_call_id: "toolu_stream_read",
      exchange_context_hash: emitted[0]?.exchange_context_hash,
      ordinal: 3,
    },
  ]);
});

test("Anthropic Messages streaming does not persist a partial failed tool call", async () => {
  routeToClaude();
  testState.streamEvents = () =>
    (async function* () {
      yield {
        type: "toolcall_end",
        contentIndex: 0,
        toolCall: {
          id: "toolu_partial_stream",
          name: "read_file",
          arguments: { path: "README.md" },
        },
      };
      yield { type: "error", errorMessage: "provider failed before completion" };
    })();

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 256,
    stream: true,
    tools: [{ name: "read_file", input_schema: { type: "object" } }],
    messages: [{ role: "user", content: "Read README." }],
  });
  await response.text();
  await drainBackgroundTelemetry();

  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "anthropic_messages",
    status: "provider_error",
    tool_skill_events: [],
  });
});

async function* asyncEvents(
  events: Array<Record<string, unknown>>,
): AsyncIterable<Record<string, unknown>> {
  for (const event of events) yield event;
}

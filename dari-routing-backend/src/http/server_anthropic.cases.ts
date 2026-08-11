import { expect, test } from "bun:test";

import { decodeUntrustedProviderContinuationState } from "../interaction/provider_continuation_state";
import { drainBackgroundTelemetry } from "../telemetry/background";
import {
  handleRequest,
  postAnthropic,
  routerFetchMock,
  sseEvents,
  testModelConfig,
  testState,
} from "./server_test_fixture";

const CLAUDE = {
  provider: "anthropic",
  api: "anthropic-messages",
  model: "claude-sonnet-4-6",
};

const CLAUDE_CODE_CLIENT_HEADERS = {
  "user-agent": "claude-cli/2.1.225 (external, cli)",
  "x-app": "cli",
};

const CLAUDE_CODE_HEADERS = {
  ...CLAUDE_CODE_CLIENT_HEADERS,
  "anthropic-beta": "context-management-2025-06-27,claude-code-20250219",
};

function claudeCodeMetadata(sessionId: string) {
  return {
    user_id: JSON.stringify({
      device_id: "device-shared-across-conversations",
      account_uuid: "",
      session_id: sessionId,
    }),
  };
}

test("Claude Code compatibility probe succeeds", async () => {
  const response = await handleRequest(
    new Request("https://routing.test/api/hello", { method: "HEAD" }),
  );

  expect(response.status).toBe(200);
  expect(await response.text()).toBe("");
});

test("Anthropic Messages endpoint routes images and returns client-carried thinking state", async () => {
  routeToClaude();
  testState.completionResponseOverride = {
    responseId: "provider_message",
    timestamp: 1_700_000_000_000,
    stopReason: "toolUse",
    usage: { input: 10, output: 4, cacheRead: 2, cacheWrite: 1, totalTokens: 17 },
    content: [
      { type: "thinking", thinking: "Inspect first.", thinkingSignature: "native-signature" },
      { type: "text", text: "I will inspect it." },
      { type: "toolCall", id: "toolu_inspect", name: "inspect_image", arguments: { path: "image.png" } },
    ],
  };

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    thinking: { type: "adaptive" },
    output_config: { effort: "high" },
    system: [{ type: "text", text: "Use tools." }],
    tools: [{ name: "inspect_image", input_schema: { type: "object" } }],
    messages: [{
      role: "user",
      content: [
        { type: "text", text: "Describe this." },
        { type: "image", source: { type: "base64", media_type: "image/png", data: "aW1hZ2U=" } },
      ],
    }],
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("x-dari-selected-model")).toBe("anthropic/claude-sonnet-4-6");
  const body = await response.json();
  expect(body).toMatchObject({
    type: "message",
    role: "assistant",
    model: "anthropic/claude-sonnet-4-6",
    stop_reason: "tool_use",
    content: [
      { type: "thinking", thinking: "Inspect first." },
      { type: "text", text: "I will inspect it." },
      { type: "tool_use", id: "toolu_inspect", name: "inspect_image" },
    ],
    dari_routing: { selected_model: "anthropic/claude-sonnet-4-6", reasoning_effort: "high" },
  });
  expect(decodeUntrustedProviderContinuationState(body.content[0].signature)).toEqual({
    kind: "anthropic_thinking",
    source: CLAUDE,
    thinking: "Inspect first.",
    signature: "native-signature",
  });
  expect(testState.providerCalls.at(-1)).toMatchObject({
    model: "anthropic/claude-sonnet-4-6",
    selectedReasoningEffort: "high",
    request: {
      source_protocol: "anthropic_messages",
      messages: [
        { role: "system", content: "Use tools." },
        {
          role: "user",
          content: [
            { type: "text", text: "Describe this." },
            { type: "image_url", image_url: { url: "data:image/png;base64,aW1hZ2U=" } },
          ],
        },
      ],
    },
  });
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)).toMatchObject({
    source_protocol: "anthropic_messages",
    request_kind: "user_message",
    message_count: 1,
    has_tools: true,
    provider_call: {
      stop_reason: "tool_use",
      usage: {
        input_tokens: 10,
        cache_read_tokens: 2,
        cache_write_tokens: 1,
        output_tokens: 4,
        total_tokens: 17,
      },
    },
    tool_skill_events: [
      {
        event_type: "tool_call",
        tool_call_id: "toolu_inspect",
        capability_id: "inspect_image",
        observed_name: "inspect_image",
        skill_version: null,
        evidence_source: "model_tool_call",
        ordinal: 2,
      },
    ],
  });
  expect(testState.ingestPayloads.at(-1)?.request_metadata).toEqual({
    schema_version: 1,
    item_counts: {
      total: 1,
      message: 1,
      reasoning: 0,
      tool_call: 0,
      tool_result: 0,
      hosted_tool_call: 0,
      hosted_tool_result: 0,
    },
    message_role_counts: {
      system: 0,
      developer: 0,
      user: 1,
      assistant: 0,
    },
    tool_call_counts: {
      function: 0,
      custom: 0,
      hosted: 0,
    },
    declared_tool_counts: {
      total: 1,
      function: 1,
      custom: 0,
      hosted: 0,
    },
    item_content_modality_counts: {
      text: 1,
      image: 1,
    },
    continuation_state_counts: {
      total: 0,
      openai_reasoning: 0,
      anthropic_thinking: 0,
      anthropic_redacted_thinking: 0,
    },
    instructions_present: true,
    reasoning_history_present: false,
    prompt_cache_key_present: false,
    user_present: false,
    controls: {
      reasoning_effort: "high",
      reasoning_enabled: true,
    },
  });
});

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

test("Anthropic Messages endpoint accepts the legacy Claude Code beta marker without a session", async () => {
  routeToClaude((body) => {
    expect(body.client_harness).toBe("claude_code");
  });

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
    },
    {
      ...CLAUDE_CODE_HEADERS,
    },
  );

  expect(response.status).toBe(200);
});

test("Claude Code title and coding requests share identity without duplicate Dari titles", async () => {
  routeToClaude();
  const sessionId = "11111111-2222-4333-8444-555555555555";
  const [first, second] = await Promise.all([
    postAnthropic(
      {
        model: "dari/routing",
        max_tokens: 32_000,
        metadata: claudeCodeMetadata(sessionId),
        messages: [{ role: "user", content: "<session>\nFix the parser test\n</session>" }],
        tools: [],
        output_config: {
          format: {
            type: "json_schema",
            schema: {
              type: "object",
              properties: { title: { type: "string" } },
              required: ["title"],
              additionalProperties: false,
            },
          },
        },
      },
      {
        ...CLAUDE_CODE_CLIENT_HEADERS,
        "x-claude-code-session-id": sessionId,
      },
    ),
    postAnthropic(
      {
        model: "dari/routing",
        max_tokens: 100,
        metadata: claudeCodeMetadata(sessionId),
        messages: [{ role: "user", content: "actual coding request" }],
        tools: [{ name: "Read", input_schema: { type: "object" } }],
      },
      {
        ...CLAUDE_CODE_CLIENT_HEADERS,
        "x-claude-code-session-id": sessionId,
      },
    ),
  ]);
  await drainBackgroundTelemetry();

  const firstBody = await first.json();
  const secondBody = await second.json();
  expect(firstBody.dari_routing.conversation_id).toBe(
    secondBody.dari_routing.conversation_id,
  );
  expect(firstBody.dari_routing.conversation_id).toMatch(
    /^hconv_[0-9a-f]{58}$/,
  );
  expect(firstBody.dari_routing.conversation_id).not.toContain(
    sessionId,
  );
  expect(testState.titleEligibilityRequests).toHaveLength(1);
  expect(testState.titleRequests).toHaveLength(1);
  expect(testState.titleUpdates).toHaveLength(1);
  const titleRequest = testState.ingestPayloads.find(
    (payload) => payload.has_tools === false,
  );
  const codingRequest = testState.ingestPayloads.find(
    (payload) => payload.has_tools === true,
  );
  expect(testState.titleEligibilityRequests[0]).toEqual({
    requestId: "rreq_test",
    trigger: "user_turn",
  });
  expect(titleRequest?.request_kind).toBe("other");
  expect(codingRequest?.request_kind).toBe("user_message");
});

test("Claude Code user structured output remains a genuine user request", async () => {
  routeToClaude();
  const sessionId = "22222222-3333-4444-8555-666666666666";
  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 64_000,
      metadata: claudeCodeMetadata(sessionId),
      messages: [{
        role: "user",
        content: "Return a title field describing this request.",
      }],
      thinking: { type: "adaptive" },
      context_management: {
        edits: [{ type: "clear_thinking_20251015", keep: "all" }],
      },
      tools: [],
      output_config: {
        effort: "high",
        format: {
          type: "json_schema",
          schema: {
          type: "object",
          properties: { title: { type: "string" } },
          required: ["title"],
          additionalProperties: false,
        },
        },
      },
    },
    {
      ...CLAUDE_CODE_HEADERS,
      "x-claude-code-session-id": sessionId,
    },
  );
  expect(response.status).toBe(200);
  await drainBackgroundTelemetry();

  expect(testState.ingestPayloads.at(-1)?.request_kind).toBe("user_message");
  expect(testState.titleEligibilityRequests).toEqual([
    { requestId: "rreq_test", trigger: "user_turn" },
  ]);
});

test("Claude Code session headers identify tool continuations without the legacy beta marker", async () => {
  routeToClaude((body) => {
    expect(body.client_harness).toBe("claude_code");
  });
  const sessionId = "33333333-4444-4555-8666-777777777777";
  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 4096,
      metadata: claudeCodeMetadata(sessionId),
      tools: [{ name: "Read", input_schema: { type: "object" } }],
      messages: [
        { role: "user", content: "Read README." },
        {
          role: "assistant",
          content: [{
            type: "tool_use",
            id: "toolu_read",
            name: "Read",
            input: { file_path: "README.md" },
          }],
        },
        {
          role: "user",
          content: [
            {
              type: "tool_result",
              tool_use_id: "toolu_read",
              content: "README contents",
            },
            {
              type: "text",
              text: "<system-reminder>Continue the current task.</system-reminder>",
            },
          ],
        },
      ],
    },
    {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": sessionId,
    },
  );
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads.at(-1)?.request_kind).toBe(
    "tool_continuation",
  );
});

test("generic Anthropic tool results with genuine user text remain user turns", async () => {
  routeToClaude((body) => {
    expect(body).not.toHaveProperty("client_harness");
  });
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{ name: "Read", input_schema: { type: "object" } }],
    messages: [
      { role: "user", content: "Read README." },
      {
        role: "assistant",
        content: [{
          type: "tool_use",
          id: "toolu_read",
          name: "Read",
          input: { file_path: "README.md" },
        }],
      },
      {
        role: "user",
        content: [
          {
            type: "tool_result",
            tool_use_id: "toolu_read",
            content: "README contents",
          },
          { type: "text", text: "Now also inspect the tests." },
        ],
      },
    ],
  });
  await drainBackgroundTelemetry();

  expect(response.status).toBe(200);
  expect(testState.ingestPayloads.at(-1)?.request_kind).toBe("user_message");
  expect(testState.ingestPayloads.at(-1)?.tool_result_observations).toEqual([
    {
      tool_call_id: "toolu_read",
      exchange_context_hash: expect.any(String),
      ordinal: 2,
    },
  ]);
});

test("Claude Code rejects conflicting header and metadata session identities", async () => {
  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      metadata: claudeCodeMetadata("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"),
      messages: [{ role: "user", content: "hello" }],
    },
    {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": "11111111-2222-4333-8444-555555555555",
    },
  );

  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({
    type: "error",
    error: {
      type: "invalid_request_error",
      message: "Claude Code session identity fields must agree.",
    },
  });
  expect(testState.providerCalls).toHaveLength(0);
});

test("Claude Code rejects malformed session identity without the legacy beta marker", async () => {
  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
    },
    {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": "not-a-uuid",
    },
  );

  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({
    type: "error",
    error: {
      type: "invalid_request_error",
      message: "x-claude-code-session-id must be a UUID.",
    },
  });
  expect(testState.providerCalls).toHaveLength(0);
});

test("Claude Code sessions remain separate", async () => {
  routeToClaude();
  const first = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "same prompt" }],
    },
    {
      ...CLAUDE_CODE_HEADERS,
      "x-claude-code-session-id": "11111111-2222-4333-8444-555555555555",
    },
  );
  const second = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "same prompt" }],
    },
    {
      ...CLAUDE_CODE_HEADERS,
      "x-claude-code-session-id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
    },
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await second.json()).dari_routing.conversation_id,
  );
});

test("Anthropic Messages endpoint does not trust partial Claude Code identity", async () => {
  routeToClaude((body) => {
    expect(body).not.toHaveProperty("client_harness");
  });

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
    },
    {
      "user-agent": "claude-cli/2.1.218 (external, sdk-cli)",
      "x-app": "cli",
    },
  );

  expect(response.status).toBe(200);
});

test("Anthropic Messages endpoint does not trust a session header without Claude CLI markers", async () => {
  routeToClaude((body) => {
    expect(body).not.toHaveProperty("client_harness");
  });

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 100,
      messages: [{ role: "user", content: "hello" }],
    },
    {
      "x-claude-code-session-id": "11111111-2222-4333-8444-555555555555",
    },
  );

  expect(response.status).toBe(200);
});

test("Anthropic Messages endpoint streams native event frames", async () => {
  routeToClaude();
  const thinking = { type: "thinking", thinking: "Inspect first.", thinkingSignature: "native-signature" };
  const text = { type: "text", text: "Done." };
  const terminal = {
    responseId: "provider_message",
    timestamp: 1_700_000_000_000,
    stopReason: "stop",
    usage: { input: 10, output: 4, totalTokens: 14 },
    content: [thinking, text],
  };
  testState.streamEvents = () => asyncEvents([
    { type: "thinking_start", contentIndex: 0, partial: terminal },
    { type: "thinking_delta", contentIndex: 0, delta: "Inspect first.", partial: terminal },
    { type: "thinking_end", contentIndex: 0, partial: terminal },
    { type: "text_start", contentIndex: 1, partial: terminal },
    { type: "text_delta", contentIndex: 1, delta: "Done.", partial: terminal },
    { type: "text_end", contentIndex: 1, partial: terminal },
    { type: "done", message: terminal },
  ]);

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    stream: true,
    thinking: { type: "adaptive" },
    output_config: { effort: "high" },
    messages: [{ role: "user", content: "Think, then answer." }],
  });
  const events = sseEvents(await response.text());

  expect(response.status).toBe(200);
  expect(events.map((event) => event.event)).toEqual([
    "message_start",
    "content_block_start",
    "content_block_delta",
    "content_block_delta",
    "content_block_stop",
    "content_block_start",
    "content_block_delta",
    "content_block_stop",
    "message_delta",
    "message_stop",
  ]);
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

test("Anthropic Messages endpoint sends flattened tool_reference text to the provider", async () => {
  routeToClaude();

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{ name: "search_tools", input_schema: { type: "object" } }],
    messages: [
      { role: "user", content: "Find the right tool." },
      {
        role: "assistant",
        content: [{ type: "tool_use", id: "toolu_search", name: "search_tools", input: {} }],
      },
      {
        role: "user",
        content: [{
          type: "tool_result",
          tool_use_id: "toolu_search",
          content: [
            { type: "text", text: "Matched 1 tool." },
            { type: "tool_reference", tool_name: "repo_alpha" },
          ],
        }],
      },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls.at(-1)?.request).toMatchObject({
    messages: [
      { role: "user", content: "Find the right tool." },
      { role: "assistant" },
      {
        role: "tool",
        tool_call_id: "toolu_search",
        content: [
          { type: "text", text: "Matched 1 tool." },
          { type: "text", text: "Referenced tool: repo_alpha" },
        ],
      },
    ],
  });
});

test("Anthropic Messages endpoint rejects malformed tool_reference blocks", async () => {
  routeToClaude();

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    messages: [{
      role: "user",
      content: [{
        type: "tool_result",
        tool_use_id: "toolu_search",
        content: [{ type: "tool_reference" }],
      }],
    }],
  });

  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    type: "error",
    error: {
      type: "invalid_request_error",
      message: "messages.0.content.0.content.0.tool_name must be a non-empty string.",
    },
  });
});

test("Anthropic Messages endpoint uses Anthropic error envelopes", async () => {
  const response = await postAnthropic({
    model: "not-routing",
    max_tokens: 100,
    messages: [{ role: "user", content: "hello" }],
  });

  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({
    type: "error",
    error: { type: "invalid_request_error", message: "Only model 'dari/routing' is supported." },
  });
});

function routeToClaude(
  resolveBodyCheck?: (body: Record<string, unknown>) => void,
): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "anthropic/claude-sonnet-4-6",
        reasoning_effort: "high",
        reason: "reasoning and images",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck,
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["anthropic/claude-sonnet-4-6"],
      provider_keys: { anthropic: "sk-anthropic" },
      provider_key_sources: { anthropic: "user" },
      model_thinking_levels: { "anthropic/claude-sonnet-4-6": ["medium", "high"] },
      model_configs: {
        "anthropic/claude-sonnet-4-6": testModelConfig(
          "anthropic/claude-sonnet-4-6",
          { input: 3, output: 15 },
          ["medium", "high"]
        ),
      },
      evals: [],
    },
  });
}

async function* asyncEvents(events: Array<Record<string, unknown>>): AsyncIterable<Record<string, unknown>> {
  yield* events;
}

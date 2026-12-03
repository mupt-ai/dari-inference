import { expect, test } from "bun:test";

import { decodeUntrustedProviderContinuationState } from "@mupt-ai/dari-gateway/interaction/provider_continuation_state";
import { drainBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import {
  handleRequest,
  postAnthropic,
  routerBase,
  routerFetchMock,
  sseEvents,
  testModelConfig,
  testState,
} from "./server_test_fixture";
import {
  CLAUDE_CODE_CLIENT_HEADERS,
  routeToClaude,
} from "./server_anthropic_test_support";

const CLAUDE = {
  provider: "anthropic",
  api: "anthropic-messages",
  model: "claude-sonnet-4-6",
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
      sourceProtocol: "anthropic_messages",
      instructions: "Use tools.",
      items: [
        {
          type: "message",
          role: "user",
          content: [
            { type: "text", text: "Describe this." },
            { type: "image", url: "data:image/png;base64,aW1hZ2U=" },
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
      google_thought_signatures: 0,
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

test("Anthropic Messages reuses the previous decision after a multi-block text reply", async () => {
  routeToClaude();
  testState.completionResponseOverride = {
    responseId: "provider_message",
    timestamp: 1_700_000_000_000,
    stopReason: "stop",
    usage: { input: 10, output: 4, totalTokens: 14 },
    content: [
      { type: "text", text: "First block." },
      { type: "text", text: "Second block." },
    ],
  };
  const firstRequest = {
    model: "dari/routing",
    max_tokens: 4096,
    messages: [{ role: "user", content: "First turn." }],
  };
  const first = await postAnthropic(firstRequest);
  const firstBody = await first.json();
  await Bun.sleep(0);
  const stored = testState.prefixStatePayloads.at(-1)?.prefix_entry as
    | Record<string, unknown>
    | undefined;
  expect(stored).toBeDefined();
  const {
    prefix_hash: hash,
    loose_prefix_hash: looseHash,
    ...storedFields
  } = stored!;

  testState.selectorRequests = [];
  routeToClaude(undefined, [{
    ...storedFields,
    hash,
    loose_hash: looseHash,
    updated_at: new Date().toISOString(),
  }]);
  const second = await postAnthropic({
    ...firstRequest,
    messages: [
      ...firstRequest.messages,
      { role: "assistant", content: firstBody.content },
      { role: "user", content: "Second turn." },
    ],
  });

  expect(second.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(testState.providerCalls.at(-1)?.model).toBe(
    "anthropic/claude-sonnet-4-6",
  );
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.decision_details).toMatchObject({
    routing_lease: {
      lease_turns: 10,
      completed_turns: 1,
      turn_in_lease: 2,
    },
  });
});

test("Claude Code reuses its lease when the declared tools change", async () => {
  routeToClaude();
  testState.completionResponseOverride = {
    responseId: "provider_message",
    timestamp: 1_700_000_000_000,
    stopReason: "toolUse",
    usage: { input: 10, output: 4, totalTokens: 14 },
    content: [
      {
        type: "thinking",
        thinking: "Read the file first.",
        thinkingSignature: "native-signature",
      },
      {
        type: "toolCall",
        id: "toolu_read",
        name: "Read",
        arguments: { file_path: "README.md" },
      },
    ],
  };
  const sessionId = "44444444-5555-4666-8777-888888888888";
  const headers = {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": sessionId,
  };
  const firstRequest = {
    model: "dari/routing",
    max_tokens: 4096,
    metadata: claudeCodeMetadata(sessionId),
    tools: [{ name: "Read", input_schema: { type: "object" } }],
    messages: [{ role: "user", content: "Inspect the README." }],
  };
  const first = await postAnthropic(firstRequest, headers);
  const firstBody = await first.json();
  await Bun.sleep(0);
  const stored = testState.prefixStatePayloads.at(-1)?.prefix_entry as
    | Record<string, unknown>
    | undefined;
  expect(stored).toBeDefined();
  const {
    prefix_hash: hash,
    loose_prefix_hash: looseHash,
    ...storedFields
  } = stored!;

  const resolveBodies: Record<string, unknown>[] = [];
  testState.selectorRequests = [];
  routeToClaude(
    (body) => resolveBodies.push(body),
    (body) => body.conversation_id === storedFields.conversation_id
      ? [{
          ...storedFields,
          hash,
          loose_hash: looseHash,
          updated_at: new Date().toISOString(),
        }]
      : [],
  );
  const second = await postAnthropic({
    ...firstRequest,
    tools: [
      ...firstRequest.tools,
      { name: "Glob", input_schema: { type: "object" } },
    ],
    messages: [
      ...firstRequest.messages,
      { role: "assistant", content: firstBody.content },
      {
        role: "user",
        content: [{
          type: "tool_result",
          tool_use_id: "toolu_read",
          content: "README contents",
        }],
      },
    ],
  }, headers);

  expect(second.status).toBe(200);
  expect(resolveBodies.some(
    (body) => body.conversation_id === storedFields.conversation_id,
  )).toBe(true);
  expect(testState.selectorRequests).toEqual([]);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.decision_details).toMatchObject({
    decision_source: "lease_hold",
  });
});

test("Anthropic Messages endpoint accepts the legacy Claude Code beta marker without a session", async () => {
  routeToClaude((body) => {
    // Hosted resolve serves no plan limited to one client, so it is never told the client.
    expect(body).not.toHaveProperty("client_harness");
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

test("Claude Code explicit auxiliary checks group without creating prefix or lease state", async () => {
  routeToCheapAndExpensive();
  const sessionId = "99999999-aaaa-4bbb-8ccc-dddddddddddd";
  const request = {
    model: "dari/routing",
    max_tokens: 8192,
    metadata: claudeCodeMetadata(sessionId),
    thinking: { type: "disabled" },
    system: [
      { type: "text", text: "x-anthropic-billing-header: cc_version=2.1.252;" },
      {
        type: "text",
        text: "You are a security monitor for autonomous AI coding agents.\n\n## Context",
      },
    ],
    messages: [
      { role: "user", content: "User configuration" },
      { role: "user", content: "<transcript>tool call</transcript>" },
    ],
  };
  const headers = {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-request-class": "auxiliary",
    "x-claude-code-session-id": sessionId,
  };

  const [first, second] = await Promise.all([
    postAnthropic(request, headers),
    postAnthropic(request, headers),
  ]);
  const firstBody = await first.json();
  const secondBody = await second.json();
  await drainBackgroundTelemetry();

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  expect(firstBody.dari_routing.conversation_id).toMatch(
    /^hconv_[0-9a-f]{58}$/,
  );
  expect(secondBody.dari_routing.conversation_id).toBe(
    firstBody.dari_routing.conversation_id,
  );
  expect(testState.ingestPayloads.map((payload) => payload.request_kind)).toEqual([
    "other",
    "other",
  ]);
  expect(testState.titleEligibilityRequests).toEqual([]);
});

// Two models far enough apart in price that "cheapest" is unambiguous, and
// more than one candidate so ordinary turns still reach the selector.
function routeToCheapAndExpensive(
  resolveBodyCheck?: (body: Record<string, unknown>) => void,
  creditExhausted = false,
  prefixHits: (body: Record<string, unknown>) => unknown[] = () => [],
): void {
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: "anthropic/claude-opus-4-6",
        reasoning_effort: "high",
        reason: "hard problem",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck,
    resolveResponse: (body) => ({
      organization_id: "org_1",
      credit_exhausted: creditExhausted,
      enabled_models: ["anthropic/claude-opus-4-6", "anthropic/claude-haiku-4-6"],
      provider_keys: { anthropic: "sk-…" },
      provider_key_sources: { anthropic: "user" },
      model_thinking_levels: {
        "anthropic/claude-opus-4-6": ["off", "high"],
        "anthropic/claude-haiku-4-6": ["off", "low"],
      },
      model_prices: {
        "anthropic/claude-opus-4-6": { input: 15, output: 75 },
        "anthropic/claude-haiku-4-6": { input: 1, output: 5 },
      },
      model_configs: {
        "anthropic/claude-opus-4-6": testModelConfig(
          "anthropic/claude-opus-4-6",
          { input: 15, output: 75 },
          ["off", "high"],
        ),
        "anthropic/claude-haiku-4-6": testModelConfig(
          "anthropic/claude-haiku-4-6",
          { input: 1, output: 5 },
          ["off", "low"],
        ),
      },
      evals: [],
      prefix_hits: prefixHits(body),
    }),
  });
}

for (const requestClass of ["auxiliary", "compaction", "side_reply"]) {
  test(`Claude ${requestClass} rejects exhausted credits without selection or provider calls`, async () => {
    routeToCheapAndExpensive(undefined, true);
    const response = await postAnthropic({ model: "dari/routing", max_tokens: 100,
      messages: [{ role: "user", content: "background work" }],
    }, { ...CLAUDE_CODE_CLIENT_HEADERS, "x-claude-code-request-class": requestClass });
    expect(response.status).toBe(402);
    expect((await response.json()).error.message).toBe("Organization credits are exhausted.");
    expect(testState.selectorRequests).toHaveLength(0);
    expect(testState.providerCalls).toHaveLength(0);
    expect(testState.prefixStatePayloads).toHaveLength(0);
  });
  test(`Claude ${requestClass} is isolated from the main loop and never writes lease state`, async () => {
    routeToCheapAndExpensive();
    const sessionId = "77777777-2222-4333-8444-555555555555";
    const request = {
      model: "dari/routing", max_tokens: 100,
      messages: [{ role: "user", content: "same first task" }],
    };
    const headers = { ...CLAUDE_CODE_CLIENT_HEADERS, "x-claude-code-session-id": sessionId };
    const main = await postAnthropic(request, { ...headers, "x-claude-code-request-class": "main" });
    const mainBody = await main.json();
    await drainBackgroundTelemetry();
    const mainReport = testState.ingestPayloads.at(-1)!;
    const prefixWrites = testState.prefixStatePayloads.length;
    const selectorCalls = testState.selectorRequests.length;
    const backgroundResolves: Record<string, unknown>[] = [];
    routeToCheapAndExpensive((body) => backgroundResolves.push(body));
    const background = await postAnthropic({ ...request, messages: [
      ...request.messages,
      { role: "assistant", content: "done" },
      { role: "user", content: "[SUGGESTION MODE: predict next input]" },
    ] }, { ...headers, "x-claude-code-request-class": requestClass });
    const body = await background.json();
    await drainBackgroundTelemetry();
    expect(background.status).toBe(200);
    expect(body.dari_routing.conversation_id).not.toBe(mainBody.dari_routing.conversation_id);
    expect(testState.selectorRequests.length).toBe(selectorCalls);
    expect(testState.prefixStatePayloads.length).toBe(prefixWrites);
    // The second resolve only reads the main conversation's latest row.
    expect(backgroundResolves.map((resolve) => resolve.conversation_id)).toEqual([
      undefined,
      mainBody.dari_routing.conversation_id,
    ]);
    expect(backgroundResolves.map((resolve) => resolve.prefix_hashes)).toEqual([undefined, undefined]);
    const report = testState.ingestPayloads.at(-1)!;
    expect(report.agent_session_id).toBe(mainReport.agent_session_id);
    expect(report.request_kind).toBe("other");
    expect(report.request_metadata).toMatchObject({ agent_context: { requestClass } });
    expect(report.decision_details).toMatchObject({ decision_source: "auxiliary_request" });
  });
}

for (const [requestClass, agentId] of [["compaction", undefined], ["side_reply", undefined], ["compaction", "agent-1"]] as const) {
  test(`Claude ${requestClass}${agentId ? " for a subagent" : ""} runs on the model its agent is on`, async () => {
    routeToCheapAndExpensive();
    const headers = {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": "77777777-3333-4333-8444-555555555555",
      ...(agentId ? { "x-claude-code-agent-id": agentId } : {}),
    };
    const turn = { model: "dari/routing", max_tokens: 100,
      messages: [{ role: "user", content: "Refactor the parser" }] };
    const agent = await postAnthropic(turn, {
      ...headers, "x-claude-code-request-class": agentId ? "subagent" : "main",
    });
    expect((await agent.json()).dari_routing.selected_model).toBe("anthropic/claude-opus-4-6");
    await drainBackgroundTelemetry();
    const stored = testState.prefixStatePayloads.at(-1)!.prefix_entry as Record<string, unknown>;
    const selectorCalls = testState.selectorRequests.length;
    // The platform returns the agent's row only for its conversation.
    routeToCheapAndExpensive(undefined, false, (body) => body.conversation_id === stored.conversation_id
      ? [{
          hash: stored.prefix_hash,
          loose_hash: stored.loose_prefix_hash,
          conversation_id: stored.conversation_id,
          model: stored.model,
          next_model: stored.next_model,
          next_reasoning_effort: stored.next_reasoning_effort,
          message_depth: stored.message_depth,
          prompt_tokens: stored.prompt_tokens,
          input_tokens: stored.input_tokens,
          cache_read_tokens: stored.cache_read_tokens,
          cache_write_tokens: stored.cache_write_tokens,
          tool_choice_fp: stored.tool_choice_fp,
          response_format_fp: stored.response_format_fp,
          reasoning_bucket: stored.reasoning_bucket,
          reason: stored.reason,
          updated_at: new Date().toISOString(),
        }]
      : []);

    const background = await postAnthropic({ ...turn, messages: [
      ...turn.messages,
      { role: "assistant", content: "done" },
      { role: "user", content: "Summarize the conversation so far." },
    ] }, { ...headers, "x-claude-code-request-class": requestClass });
    const body = await background.json();
    await drainBackgroundTelemetry();

    expect(background.status).toBe(200);
    expect(testState.selectorRequests.length).toBe(selectorCalls);
    expect(body.dari_routing.selected_model).toBe("anthropic/claude-opus-4-6");
    expect(body.dari_routing.reasoning_effort).toBe("high");
    expect(testState.ingestPayloads.at(-1)?.decision_details).toMatchObject({
      decision_source: "auxiliary_request",
      auxiliary_request: { request_class: requestClass, model: "anthropic/claude-opus-4-6" },
    });
  });
}

test("Claude missing-class security-shaped prompts remain Unknown and are not manually classified", async () => {
  routeToCheapAndExpensive();
  testState.selectorResponse = { stopReason: "stop", content: [{ type: "text", text: JSON.stringify({
    selected_model: "anthropic/claude-opus-4-6", reasoning_effort: "off", reason: "test",
  }) }] };
  const sessionId = "77777777-2222-4333-8444-555555555555";
  const response = await postAnthropic(securityCheckPayload(sessionId), {
    ...CLAUDE_CODE_CLIENT_HEADERS, "x-claude-code-session-id": sessionId,
  });
  expect(response.status).toBe(200);
  await drainBackgroundTelemetry();
  expect(testState.selectorRequests).toHaveLength(1);
  expect(testState.ingestPayloads.at(-1)?.request_metadata).toMatchObject({ agent_context: { requestClass: "unknown" } });
});

test("Claude workflow agents share their session but not their prefix/lease namespace", async () => {
  routeToCheapAndExpensive();
  const headers = { ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": "77777777-2222-4333-8444-555555555555" };
  const request = { model: "dari/routing", max_tokens: 100,
    messages: [{ role: "user", content: "Identical task" }] };
  for (const [requestClass, agentId] of [["main", undefined], ["subagent", "a"], ["subagent", "b"], ["workflow", "a"]]) {
    const response = await postAnthropic(request, { ...headers,
      "x-claude-code-request-class": requestClass!,
      ...(agentId ? { "x-claude-code-agent-id": agentId } : {}),
    });
    expect(response.status).toBe(200);
    await drainBackgroundTelemetry();
  }
  expect(new Set(testState.ingestPayloads.map((report) => report.agent_session_id)).size).toBe(1);
  expect(new Set(testState.ingestPayloads.map((report) => report.conversation_id)).size).toBe(4);
  expect(new Set(testState.prefixStatePayloads.map((report) => (report.prefix_entry as Record<string, unknown>).prefix_hash)).size).toBe(4);
});

function securityCheckPayload(sessionId: string) {
  return {
    model: "dari/routing",
    max_tokens: 8192,
    metadata: claudeCodeMetadata(sessionId),
    thinking: { type: "disabled" },
    system: [
      {
        type: "text",
        text: "You are a security monitor for autonomous AI coding agents.\n\n## Context",
      },
    ],
    messages: [{ role: "user", content: "<transcript>rm -rf build</transcript>" }],
  };
}

test("Claude Code auto-mode security checks skip selection and run on the cheapest model", async () => {
  routeToCheapAndExpensive();
  const sessionId = "77777777-bbbb-4ccc-8ddd-eeeeeeeeeeee";

  const response = await postAnthropic(securityCheckPayload(sessionId), {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-request-class": "auxiliary",
    "x-claude-code-session-id": sessionId,
  });
  const body = await response.json();

  expect(response.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(body.dari_routing.selected_model).toBe("anthropic/claude-haiku-4-6");
  // Thinking is disabled on the safety check, so "off" is both the compatible
  // level and the cheapest pair on the roster.
  expect(body.dari_routing.reasoning_effort).toBe("off");
});

test("Claude Code title requests skip selection and run on the cheapest model", async () => {
  routeToCheapAndExpensive();
  const sessionId = "88888888-bbbb-4ccc-8ddd-eeeeeeeeeeee";

  const response = await postAnthropic(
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
      "x-claude-code-request-class": "auxiliary",
      "x-claude-code-session-id": sessionId,
    },
  );
  const body = await response.json();

  expect(response.status).toBe(200);
  expect(testState.selectorRequests).toEqual([]);
  expect(body.dari_routing.selected_model).toBe("anthropic/claude-haiku-4-6");
});

test("Ordinary Claude Code turns still reach the selector", async () => {
  routeToCheapAndExpensive();
  const sessionId = "99999999-bbbb-4ccc-8ddd-eeeeeeeeeeee";

  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 8192,
      metadata: claudeCodeMetadata(sessionId),
      messages: [{ role: "user", content: "Refactor the parser" }],
    },
    {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": sessionId,
    },
  );
  const body = await response.json();

  expect(response.status).toBe(200);
  expect(testState.selectorRequests.length).toBe(1);
  expect(body.dari_routing.selected_model).toBe("anthropic/claude-opus-4-6");
});

test("Claude Code title and coding requests use separate prefix identities without duplicate Dari titles", async () => {
  routeToCheapAndExpensive();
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
        "x-claude-code-request-class": "auxiliary",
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
  expect(firstBody.dari_routing.conversation_id).not.toBe(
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
    // Hosted resolve serves no plan limited to one client, so it is never told the client.
    expect(body).not.toHaveProperty("client_harness");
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

test("Claude Code serves conflicting header and metadata sessions on the header session", async () => {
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

  expect(response.status).toBe(200);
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

test("Claude Code subagents remain separate from their parent and each other", async () => {
  routeToClaude();
  const sessionId = "11111111-2222-4333-8444-555555555555";
  const sessionHeaders = {
    ...CLAUDE_CODE_HEADERS,
    "x-claude-code-session-id": sessionId,
  };
  const request = {
    model: "dari/routing",
    max_tokens: 100,
    metadata: claudeCodeMetadata(sessionId),
    messages: [{ role: "user", content: "same prompt" }],
  };

  const main = await postAnthropic(request, sessionHeaders);
  const firstSubagent = await postAnthropic(request, {
    ...sessionHeaders,
    "x-claude-code-agent-id": "a176918a3b6ce544b",
  });
  const repeatedSubagent = await postAnthropic(request, {
    ...sessionHeaders,
    "x-claude-code-agent-id": "a176918a3b6ce544b",
  });
  const otherSubagent = await postAnthropic(request, {
    ...sessionHeaders,
    "x-claude-code-agent-id": "b176918a3b6ce544b",
  });

  const mainId = (await main.json()).dari_routing.conversation_id;
  const firstSubagentId = (
    await firstSubagent.json()
  ).dari_routing.conversation_id;
  expect(firstSubagentId).toBe(
    (await repeatedSubagent.json()).dari_routing.conversation_id,
  );
  expect(firstSubagentId).not.toBe(mainId);
  expect((await otherSubagent.json()).dari_routing.conversation_id).not.toBe(
    firstSubagentId,
  );
  // Conversation grouping changes, but Claude's own session cache affinity
  // remains shared across the parent and its subagents.
  expect(testState.providerCalls.at(-1)?.sessionId).toBe(sessionId);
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

test("Anthropic Messages endpoint preserves tool references in canonical input", async () => {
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
    sourceProtocol: "anthropic_messages",
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "Find the right tool." }] },
      {
        type: "tool_call",
        callId: "toolu_search",
        kind: "function",
        name: "search_tools",
      },
      {
        type: "tool_result",
        callId: "toolu_search",
        output: [
          { type: "text", text: "Matched 1 tool." },
          { type: "tool_reference", toolName: "repo_alpha" },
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
    error: { type: "invalid_request_error", message: "Only model 'dari/routing' or 'dari/model/<model>' is supported. Name a catalog model as 'dari/model/<provider>/<model>', such as 'dari/model/openai/gpt-5.5'; GET /v1/models lists them." },
  });
});

test("Anthropic Messages endpoint returns router compatibility rejections as invalid requests", async () => {
  // A ChatGPT subscription serves OpenAI models through a provider API that
  // cannot carry output_config.format, so candidate compatibility rejects it.
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      enabled_models: ["openai/gpt-6-luna"],
      provider_keys: {},
      provider_credentials: {
        "openai/gpt-6-luna": { apiKey: "chatgpt-oauth", subscription: "openai_codex", credentialId: "cred_codex" },
      },
      model_configs: {
        "openai/gpt-6-luna": testModelConfig(
          "openai/gpt-6-luna",
          { input: 0.1, output: 0.5 },
          ["medium"],
          { provider: "openai-codex", api: "openai-codex-responses" },
        ),
      },
    },
  });

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 100,
    messages: [{ role: "user", content: "hello" }],
    output_config: {
      format: {
        type: "json_schema",
        schema: { type: "object", properties: { title: { type: "string" } } },
      },
    },
  });

  expect(response.status).toBe(400);
  expect(await response.json()).toEqual({
    type: "error",
    error: {
      type: "invalid_request_error",
      message: "Structured output is not supported by any enabled model for this router.",
    },
  });
  expect(testState.providerCalls).toEqual([]);
});

async function* asyncEvents(events: Array<Record<string, unknown>>): AsyncIterable<Record<string, unknown>> {
  yield* events;
}

// —— Anthropic-compatible model discovery ————————————————————————————————
// Claude Desktop / Cowork gateway configuration probes GET /v1/models with
// the Anthropic SDK: x-api-key auth plus an anthropic-version header. The
// endpoint must accept that auth form and answer in the Anthropic list
// shape, while bare-bearer Codex discovery keeps the Codex catalog shape.

const ANTHROPIC_MODELS_BODY = {
  data: ["Mythos", "Opus", "Fable", "Sonnet", "Haiku"].map((tier) => ({
    type: "model",
    id: tier.toLowerCase(),
    display_name: `Dari Routing (${tier} tier)`,
    created_at: "2026-01-01T00:00:00Z",
  })),
  first_id: "mythos",
  last_id: "haiku",
  has_more: false,
};

function modelsRequest(headers: Record<string, string>): Promise<Response> {
  return handleRequest(
    new Request("https://routing.test/rtr_managed/v1/models", {
      method: "GET",
      headers,
    }),
  );
}

test("models discovery with x-api-key and anthropic-version returns the Anthropic list shape", async () => {
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
    },
    resolveResponse: { ...routerBase, evals: [] },
  });

  const response = await modelsRequest({
    "x-api-key": "dak_router",
    "anthropic-version": "2023-06-01",
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(await response.json()).toEqual(ANTHROPIC_MODELS_BODY);
});

test("models discovery with x-api-key alone authenticates and returns the Anthropic list shape", async () => {
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
    },
    resolveResponse: { ...routerBase, evals: [] },
  });

  const response = await modelsRequest({ "x-api-key": "dak_router" });

  expect(response.status).toBe(200);
  expect(await response.json()).toEqual(ANTHROPIC_MODELS_BODY);
});

test("models discovery with bearer auth and anthropic-version returns the Anthropic list shape", async () => {
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
    },
    resolveResponse: { ...routerBase, evals: [] },
  });

  const response = await modelsRequest({
    Authorization: "Bearer dak_router",
    "anthropic-version": "2023-06-01",
  });

  expect(response.status).toBe(200);
  expect(await response.json()).toEqual(ANTHROPIC_MODELS_BODY);
});

test("models discovery without any credential is rejected in the Anthropic error envelope", async () => {
  const response = await modelsRequest({ "anthropic-version": "2023-06-01" });

  expect(response.status).toBe(401);
  const body = await response.json();
  expect(body.type).toBe("error");
  expect(body.error.type).toBe("authentication_error");
});

const SAFEGUARDS = [{
  type: "dangerous_tool_use",
  classifier_context: { v: 1, permission_mode: "auto" },
}];
const SAFEGUARD_RESULTS = [{
  type: "dangerous_tool_use",
  status: {
    type: "available",
    tool_uses: { toolu_bash: { type: "evaluated", outcome: "not_flagged" } },
  },
}];
const SAFEGUARDED_TOOL_CALL = {
  responseId: "provider_message",
  timestamp: 1_700_000_000_000,
  stopReason: "toolUse",
  usage: { input: 10, output: 4, totalTokens: 14 },
  content: [{ type: "toolCall", id: "toolu_bash", name: "Bash", arguments: { command: "ls" } }],
  safeguardResults: SAFEGUARD_RESULTS,
};

test("Claude Code auto-mode safeguards pass through to the provider and back", async () => {
  routeToClaude();
  testState.completionResponseOverride = SAFEGUARDED_TOOL_CALL;

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    safeguards: SAFEGUARDS,
    tools: [{ name: "Bash", input_schema: { type: "object" } }],
    messages: [{ role: "user", content: "List the files." }],
  }, {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": "5d0ac8b3-6d0e-4b8e-9f25-1f3f7c3f6a41",
    "anthropic-beta": "claude-code-20250219,dangerous-tool-use-2026-09-03",
  });
  const body = await response.json();

  expect(response.status).toBe(200);
  expect(testState.providerCalls.at(-1)?.request?.anthropicSafeguards).toEqual({
    safeguards: SAFEGUARDS,
    betas: ["dangerous-tool-use-2026-09-03"],
  });
  expect(body.content).toEqual([{ type: "tool_use", id: "toolu_bash", name: "Bash", input: { command: "ls" } }]);
  expect(body.safeguard_results).toEqual(SAFEGUARD_RESULTS);
});

test("safeguards without their paired beta are not forwarded", async () => {
  routeToClaude();

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    safeguards: SAFEGUARDS,
    messages: [{ role: "user", content: "List the files." }],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls.at(-1)?.request?.anthropicSafeguards).toBeUndefined();
  expect((await response.json()).safeguard_results).toBeUndefined();
});

test("streamed safeguard results arrive on the final message_delta", async () => {
  routeToClaude();
  testState.streamEvents = () => asyncEvents([
    { type: "toolcall_start", contentIndex: 0, partial: SAFEGUARDED_TOOL_CALL },
    { type: "toolcall_end", contentIndex: 0, toolCall: SAFEGUARDED_TOOL_CALL.content[0], partial: SAFEGUARDED_TOOL_CALL },
    { type: "done", message: SAFEGUARDED_TOOL_CALL },
  ]);

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    stream: true,
    safeguards: SAFEGUARDS,
    tools: [{ name: "Bash", input_schema: { type: "object" } }],
    messages: [{ role: "user", content: "List the files." }],
  }, { "anthropic-beta": "dangerous-tool-use-2026-09-03" });
  const events = sseEvents(await response.text());
  const start = events.find((event) => event.event === "content_block_start");
  const delta = events.find((event) => event.event === "message_delta");

  expect(response.status).toBe(200);
  expect((start?.data as Record<string, any>).content_block.id).toBe("toolu_bash");
  expect((delta?.data as Record<string, any>).delta).toEqual({
    stop_reason: "tool_use",
    stop_sequence: null,
    safeguard_results: SAFEGUARD_RESULTS,
  });
});

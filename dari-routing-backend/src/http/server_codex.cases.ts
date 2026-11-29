import { expect, test } from "bun:test";

import {
  getModels,
  getResponses,
  handleRequest,
  postResponses,
  postResponsesZstd,
  routerBase,
  routerFetchMock,
  sseEvents,
  testState,
} from "./server_test_fixture";

const CODEX_HEADERS = {
  "thread-id": "019f930c-ba2d-7882-8dda-db915556b698",
  "x-codex-turn-metadata": JSON.stringify({
    thread_id: "019f930c-ba2d-7882-8dda-db915556b698",
  }),
};

test("codex models endpoint authenticates and returns conservative model metadata", async () => {
  testState.modelMetadataById["openai/gpt-5.5"] = {
    model: { id: "gpt-5.5", provider: "openai", api: "openai-responses", reasoning: true, input: ["text", "image"] },
    supportedThinkingLevels: ["off", "low", "medium", "high", "xhigh"],
  };
  testState.modelMetadataById["openai/gpt-5.4-mini"] = {
    model: { id: "gpt-5.4-mini", provider: "openai", api: "openai-responses", reasoning: true, input: ["text", "image"] },
    supportedThinkingLevels: ["off", "low", "medium", "high", "xhigh"],
  };
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      expect(body.api_key).toBe("dak_router");
      expect(body.prefix_hashes).toBeUndefined();
    },
    resolveResponse: {
      ...routerBase,
      evals: [],
      enabled_models: ["openai/gpt-5.5", "openai/gpt-5.4-mini"],
      model_configs: {
        "openai/gpt-5.5": {
          provider: "openai",
          native_model_id: "gpt-5.5",
          api: "openai-responses",
          context_window: 272_000,
          cost: { input: 1, output: 2 },
        },
        "openai/gpt-5.4-mini": {
          provider: "openai",
          native_model_id: "gpt-5.4-mini",
          api: "openai-responses",
          context_window: 128_000,
          cost: { input: 0.5, output: 1 },
        },
      },
    },
  });

  const response = await getModels();

  expect(response.status).toBe(200);
  expect(response.headers.get("cache-control")).toBe("no-store");
  const body = await response.json();
  // dari/routing first, then each enabled model as an explicit slug.
  expect(body.models.map((model: Record<string, unknown>) => model.slug)).toEqual([
    "dari/routing",
    "dari/model/openai/gpt-5.5",
    "dari/model/openai/gpt-5.4-mini",
  ]);
  expect(body.models[2].context_window).toBe(128_000);
  expect(body.models[0]).toEqual(
      {
        slug: "dari/routing",
        display_name: "Dari Routing",
        description: "Routes Codex HTTP Responses requests through the configured Dari model router.",
        default_reasoning_level: null,
        supported_reasoning_levels: [],
        shell_type: "shell_command",
        visibility: "list",
        supported_in_api: true,
        priority: 0,
        additional_speed_tiers: [],
        service_tiers: [],
        default_service_tier: null,
        availability_nux: null,
        upgrade: null,
        base_instructions:
          "You are Codex, a coding agent. You and the user share one workspace, and your job is to collaborate with them until their goal is genuinely handled.",
        model_messages: null,
        include_skills_usage_instructions: false,
        supports_reasoning_summaries: false,
        supports_reasoning_summary_parameter: false,
        default_reasoning_summary: "none",
        support_verbosity: false,
        default_verbosity: null,
        apply_patch_tool_type: "freeform",
        web_search_tool_type: "text",
        truncation_policy: { mode: "tokens", limit: 10_000 },
        supports_parallel_tool_calls: true,
        supports_image_detail_original: false,
        context_window: 272_000,
        max_context_window: 272_000,
        auto_compact_token_limit: 217_600,
        comp_hash: null,
        effective_context_window_percent: 95,
        experimental_supported_tools: [],
        input_modalities: ["text", "image"],
        supports_search_tool: false,
        use_responses_lite: false,
        auto_review_model_override: "dari/routing",
        tool_mode: null,
        multi_agent_version: null,
      },
  );
  expect(body).not.toHaveProperty("data");
});

test("codex models endpoint advertises text-only input for text-only routers", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["deepseek-ai/DeepSeek-V4-Pro-0813"],
      provider_keys: { fireworks: "sk-fireworks" },
      provider_key_sources: { fireworks: "user" },
      model_configs: {
        "deepseek-ai/DeepSeek-V4-Pro-0813": {
          provider: "fireworks",
          native_model_id: "accounts/fireworks/models/deepseek-v4-pro",
          api: "openai-completions",
          context_window: 131_000,
          cost: { input: 1.74, output: 3.48 },
        },
      },
    },
  });

  const response = await getModels();

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.models[0].input_modalities).toEqual(["text"]);
  expect(body.models[0].web_search_tool_type).toBeNull();
});

// Codex reads this list itself (its provider's model_catalog_url, named by
// `dari setup codex`), naming its version in the query. It drops a whole list
// over a null web-search type, so its copy names one; the CLI's keeps the null.
test("codex models endpoint serves Codex's own fetch a list it can parse", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      organization_id: "org_1",
      enabled_models: ["deepseek-ai/DeepSeek-V4-Pro-0813"],
      provider_keys: { fireworks: "sk-fireworks" },
      provider_key_sources: { fireworks: "user" },
      model_configs: {
        "deepseek-ai/DeepSeek-V4-Pro-0813": {
          provider: "fireworks",
          native_model_id: "accounts/fireworks/models/deepseek-v4-pro",
          api: "openai-completions",
          context_window: 131_000,
          cost: { input: 1.74, output: 3.48 },
        },
      },
    },
  });

  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/v1/models?client_version=0.171.0", {
      headers: { Authorization: "Bearer dak_router" },
    }),
  );

  expect(response.status).toBe(200);
  expect(response.headers.get("x-models-etag")).toMatch(/^[0-9a-f]{16}$/);
  const body = await response.json();
  expect(body.codex_direct).toBe(true);
  for (const model of body.models) {
    expect(model.web_search_tool_type).toBe("text");
    expect(model).not.toHaveProperty("tool_mode");
    expect(model).not.toHaveProperty("multi_agent_version");
  }
});

test("codex responses websocket probe returns 426 fallback", async () => {
  globalThis.fetch = (async () => {
    throw new Error("websocket fallback should not resolve router config");
  }) as unknown as typeof fetch;

  const response = await getResponses();

  expect(response.status).toBe(426);
  expect(response.headers.get("cache-control")).toBe("no-store");
  const body = await response.json();
  expect(body.error.code).toBe("unsupported_transport");
});

test("codex responses let the router choose reasoning despite Codex's global effort", async () => {
  const model = "openai/gpt-codex-medium";
  testState.selectorResponse = {
    stopReason: "stop",
    content: [{
      type: "text",
      text: JSON.stringify({
        selected_model: model,
        reasoning_effort: "medium",
        reason: "only enabled pair",
      }),
    }],
  };
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      evals: [],
      enabled_models: [model],
      model_thinking_levels: { [model]: ["medium"] },
      model_configs: {
        [model]: {
          provider: "openai",
          native_model_id: "gpt-codex-medium",
          api: "openai-responses",
          context_window: 128_000,
          supported_thinking_levels: ["medium"],
          default_thinking_level: "medium",
          cost: { input: 1, output: 2 },
        },
      },
    },
  });

  const ordinaryResponse = await postResponses({
    model: "dari/routing",
    input: "hello",
    reasoning: { effort: "high" },
  });
  expect(ordinaryResponse.status).toBe(400);
  expect(await ordinaryResponse.json()).toMatchObject({
    error: { code: "unsupported_reasoning_effort" },
  });

  const codexResponse = await postResponses({
    model: "dari/routing",
    input: "hello",
    reasoning: { effort: "high" },
  }, CODEX_HEADERS);

  expect(codexResponse.status).toBe(200);
  expect(await codexResponse.json()).toMatchObject({
    dari_routing: { selected_model: model, reasoning_effort: "medium" },
  });
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1]).toMatchObject({
    model,
    selectedReasoningEffort: "medium",
  });
  expect(testState.providerCalls[1]?.request?.reasoning).toBeUndefined();
});

// The control plane accepts only the clients a subscription is limited to,
// so a resolve naming Codex would fail every Codex request.
test("codex requests name no client harness to the control plane", async () => {
  let resolves = 0;
  globalThis.fetch = routerFetchMock({
    resolveBodyCheck: (body) => {
      resolves += 1;
      expect(body).not.toHaveProperty("client_harness");
    },
    resolveResponse: { ...routerBase, evals: [] },
  });

  const response = await postResponses({ model: "dari/routing", input: "hello" }, CODEX_HEADERS);

  expect(response.status).toBe(200);
  expect(resolves).toBeGreaterThan(0);
});

test("Codex direct model turns preserve changes to thinking effort", async () => {
  const model = "openai/gpt-5.5";
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      evals: [],
      enabled_models: [model],
      model_thinking_levels: { [model]: ["low", "high"] },
      model_configs: {
        [model]: {
          provider: "openai", native_model_id: "gpt-5.5", api: "openai-responses",
          context_window: 128_000, supported_thinking_levels: ["low", "high"],
          default_thinking_level: "high", cost: { input: 1, output: 2 },
        },
      },
    },
  });
  for (const effort of ["high", "low"]) {
    const response = await postResponses({
      model: `dari/model/${model}`, input: "hello", reasoning: { effort },
    }, CODEX_HEADERS);
    expect(response.status).toBe(200);
    expect(response.headers.get("x-dari-thinking-level")).toBe(effort);
    expect(await response.json()).toMatchObject({
      dari_routing: { selected_model: model, reasoning_effort: effort },
    });
  }
});

test("codex responses still validate malformed reasoning controls", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: "hello",
    reasoning: { effort: "extreme" },
  }, CODEX_HEADERS);

  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    error: {
      code: "unsupported_reasoning_effort",
      param: "reasoning.effort",
    },
  });
  expect(testState.providerCalls).toHaveLength(0);
});

test("codex responses preserve prompt_cache_key for final provider call", async () => {
  const response = await postResponses({
    model: "dari/routing",
    instructions: "Be terse.",
    input: [{ role: "user", content: [{ type: "input_text", text: "hello" }] }],
    tools: [
      {
        type: "function",
        name: "read_file",
        description: "Read a file.",
        parameters: { type: "object", properties: { path: { type: "string" } } },
      },
    ],
    tool_choice: "auto",
    prompt_cache_key: "codex-cache-key-1",
  });
  await Bun.sleep(0);

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.object).toBe("response");
  expect(body.output[0]).toMatchObject({ type: "message", role: "assistant" });
  const conversationId = body.dari_routing.conversation_id;
  expect(conversationId).toBeTruthy();
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[0].apiKey).toBe("sk-selector");
  expect(testState.providerCalls[0].sessionId).toBe(conversationId);
  expect(testState.providerCalls[1].sessionId).toBe("codex-cache-key-1");
  expect(testState.providerCalls[1].request).toMatchObject({
    sourceProtocol: "openai_responses",
    instructions: "Be terse.",
    promptCacheKey: "codex-cache-key-1",
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "hello" }] },
    ],
    tools: [{ kind: "function", name: "read_file" }],
  });
  expect(testState.providerCalls[1].request?.metadata?.routing).toBeUndefined();
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].conversation_id).toBe(conversationId);
  expect(testState.ingestPayloads[0]).toMatchObject({
    api_key_id: "oak_1",
    source_protocol: "openai_responses",
    request_kind: "user_message",
    message_count: 1,
    has_tools: true,
  });
  expect(testState.ingestPayloads[0].request_metadata).toEqual({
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
      image: 0,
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
    prompt_cache_key_present: true,
    user_present: false,
    controls: {
      tool_choice: "auto",
    },
  });
});

test("codex responses pass a nonblank prompt_cache_key to the provider unchanged", async () => {
  const promptCacheKey = " codex-cache-key-with-spaces ";
  const response = await postResponses({
    model: "dari/routing",
    input: "hello",
    prompt_cache_key: promptCacheKey,
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1].sessionId).toBe(promptCacheKey);
});

test("codex responses decode zstd-encoded JSON request bodies", async () => {
  const response = await postResponsesZstd({
    model: "dari/routing",
    input: "hello from compressed interactive payload",
    prompt_cache_key: "codex-zstd-cache",
  });

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.object).toBe("response");
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1].sessionId).toBe("codex-zstd-cache");
  expect(testState.providerCalls[1].request).toMatchObject({
    sourceProtocol: "openai_responses",
    promptCacheKey: "codex-zstd-cache",
    items: [{
      type: "message",
      role: "user",
      content: [{ type: "text", text: "hello from compressed interactive payload" }],
      contentShape: "string",
    }],
  });
});

test("codex responses authenticate before decoding request bodies", async () => {
  const response = await handleRequest(
    new Request("https://routing.test/rtr_managed/v1/responses", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Content-Encoding": "unknown" },
      body: "{}",
    }),
  );

  expect(response.status).toBe(401);
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(0);
});

test("codex responses reject oversized encoded JSON bodies", async () => {
  const response = await postResponses(
    { model: "dari/routing", input: "hello" },
    { "Content-Length": String(65 * 1024 * 1024) },
  );

  expect(response.status).toBe(413);
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(0);
});

test("codex responses without prompt_cache_key use conversation id for provider session", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: "hello",
  });

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1].sessionId).toBe(body.dari_routing.conversation_id);
});

test("codex responses with empty prompt_cache_key use conversation id for provider session", async () => {
  const response = await postResponses({
    model: "dari/routing",
    prompt_cache_key: "",
    input: "hello",
  });

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1].sessionId).toBe(body.dari_routing.conversation_id);
});

test("codex responses reject previous_response_id before routing", async () => {
  const response = await postResponses({
    model: "dari/routing",
    previous_response_id: "resp_123",
    input: [{ type: "function_call_output", call_id: "call_1", output: "done" }],
  });

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.param).toBe("previous_response_id");
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(0);
});

test("codex responses treat null previous_response_id as absent", async () => {
  const response = await postResponses({
    model: "dari/routing",
    previous_response_id: null,
    input: "hello",
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
});

test("codex responses reject empty input before routing", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [],
  });

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error).toMatchObject({
    message: "input must include at least one item.",
    code: "invalid_request_error",
    param: "input",
  });
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(0);
});

test("codex responses reject service tiers before routing", async () => {
  const response = await postResponses({
    model: "dari/routing",
    service_tier: "priority",
    input: "hello",
  });

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error).toMatchObject({ code: "invalid_request_error", param: "service_tier" });
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(0);
});

test("codex responses reject unsupported models before router resolution", async () => {
  globalThis.fetch = (() => {
    throw new Error("router resolution should not run");
  }) as unknown as typeof fetch;

  const response = await postResponses({ model: "gpt-5.5", input: "hello" });

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error).toMatchObject({ code: "unsupported_model", param: "model" });
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.ingestPayloads).toHaveLength(0);
});

test("codex responses reject unsupported hosted tool declarations before routing", async () => {
  for (const type of [
    "file_search",
    "code_interpreter",
    "computer_use",
    "image_generation",
    "mcp",
    "mcp_call",
  ]) {
    const response = await postResponses({
      model: "dari/routing",
      input: "use the hosted tool",
      tools: [{ type }],
    });

    expect(response.status).toBe(400);
    expect(await response.json()).toMatchObject({
      error: { code: "unsupported_tool", param: "tools" },
    });
  }
  expect(testState.providerCalls).toHaveLength(0);
  expect(testState.selectorRequests).toHaveLength(0);
});

test("codex responses preserve mixed local and hosted web search tools", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: "read the repository and search the web",
    tools: [
      { type: "function", name: "read_file", parameters: { type: "object" } },
      { type: "web_search" },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1].model).toBe("openai/gpt-4.1-mini");
  expect(testState.providerCalls[1].request?.tools).toEqual([
    { kind: "function", name: "read_file", parameters: { type: "object" } },
    { kind: "hosted", type: "web_search", config: { type: "web_search" } },
  ]);
});

test("codex responses accept completed hosted search history", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "web_search_call",
        status: "completed",
        action: { type: "search", query: "OpenAI Responses docs" },
      },
      { role: "user", content: [{ type: "input_text", text: "continue" }] },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
});

test("codex hosted search filters a mixed router to OpenAI Responses", async () => {
  globalThis.fetch = routerFetchMock({
    resolveResponse: {
      ...routerBase,
      evals: [],
      enabled_models: [
        "deepseek-ai/DeepSeek-V4-Pro-0813",
        "anthropic/claude-sonnet-4-6",
        "openai/gpt-4.1-mini",
      ],
      provider_keys: {
        fireworks: "sk-fireworks",
        anthropic: "sk-anthropic",
        openai: "sk-openai",
      },
      model_configs: {
        "deepseek-ai/DeepSeek-V4-Pro-0813": {
          provider: "fireworks",
          native_model_id: "deepseek-ai/DeepSeek-V4-Pro",
          api: "openai-completions",
          base_url: "https://fireworks.example.test",
          context_window: 128_000,
          supported_thinking_levels: ["off"],
          cost: { input: 1, output: 2 },
        },
        "anthropic/claude-sonnet-4-6": {
          provider: "anthropic",
          native_model_id: "claude-sonnet-4-6",
          api: "anthropic-messages",
          base_url: "https://anthropic.example.test",
          context_window: 128_000,
          supported_thinking_levels: ["medium"],
          cost: { input: 1, output: 2 },
        },
        "openai/gpt-4.1-mini": {
          provider: "openai",
          native_model_id: "gpt-4.1-mini",
          api: "openai-responses",
          base_url: "https://openai.example.test",
          context_window: 128_000,
          supported_thinking_levels: ["off"],
          cost: { input: 1, output: 2 },
        },
      },
    },
  });

  const response = await postResponses({
    model: "dari/routing",
    input: "Search the web for the current OpenAI Responses docs.",
    tools: [{ type: "web_search" }],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls).toHaveLength(2);
  expect(testState.providerCalls[1].model).toBe("openai/gpt-4.1-mini");
});

test("codex responses preserve namespace tools in canonical input", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [{ role: "user", content: [{ type: "input_text", text: "use a repo tool" }] }],
    tool_choice: { type: "function", namespace: "mcp__repo", name: "read_file" },
    tools: [
      {
        type: "namespace",
        name: "mcp__repo",
        description: "Repo tools.",
        tools: [
          {
            type: "function",
            name: "read_file",
            description: "Read a file.",
            parameters: { type: "object", properties: { path: { type: "string" } } },
          },
        ],
      },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls[1].request?.tools).toEqual([
    {
      kind: "function",
      namespace: "mcp__repo",
      name: "read_file",
      description: "Read a file.",
      parameters: { type: "object", properties: { path: { type: "string" } } },
    },
  ]);
  expect(testState.providerCalls[1].request?.toolChoice).toEqual({
    kind: "function",
    namespace: "mcp__repo",
    name: "read_file",
  });
});

test("codex responses preserve function call and output ids in normalized history", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      { role: "user", content: [{ type: "input_text", text: "read README" }] },
      {
        type: "function_call",
        call_id: "call_read_1",
        name: "read_file",
        arguments: { path: "README.md", lines: [1, 20] },
      },
      {
        type: "function_call_output",
        call_id: "call_read_1",
        output: "contents",
      },
      { role: "user", content: [{ type: "input_text", text: "summarize it" }] },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls[1].request?.items).toMatchObject([
    {
      type: "message",
      role: "user",
      content: [{ type: "text", text: "read README" }],
      contentShape: "parts",
    },
    {
      type: "tool_call",
      callId: "call_read_1",
      kind: "function",
      name: "read_file",
      input: "{\"path\":\"README.md\",\"lines\":[1,20]}",
    },
    {
      type: "tool_result",
      callId: "call_read_1",
      kind: "function",
      output: "contents",
      outputShape: "string",
    },
    {
      type: "message",
      role: "user",
      content: [{ type: "text", text: "summarize it" }],
      contentShape: "parts",
    },
  ]);
  await Bun.sleep(0);
  expect(testState.ingestPayloads[0].tool_result_observations).toEqual([]);
});

test("codex responses report only newly submitted trailing function outputs", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      { role: "user", content: [{ type: "input_text", text: "read both" }] },
      {
        type: "function_call",
        call_id: "call_read_1",
        name: "read_file",
        arguments: { path: "README.md" },
      },
      {
        type: "function_call",
        call_id: "call_list_1",
        name: "list_files",
        arguments: {},
      },
      {
        type: "function_call_output",
        call_id: "call_read_1",
        output: "contents",
      },
      {
        type: "function_call_output",
        call_id: "call_list_1",
        output: "README.md",
      },
    ],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  const observations = testState.ingestPayloads[0].tool_result_observations as Array<
    Record<string, unknown>
  >;
  expect(observations).toEqual([
    {
      tool_call_id: "call_read_1",
      exchange_context_hash: expect.any(String),
      ordinal: 3,
    },
    {
      tool_call_id: "call_list_1",
      exchange_context_hash: expect.any(String),
      ordinal: 4,
    },
  ]);
  expect(observations[1].exchange_context_hash).toBe(
    observations[0].exchange_context_hash
  );
});

test("codex responses preserve input image object URL shapes", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        role: "user",
        content: [
          { type: "input_text", text: "describe this" },
          { type: "input_image", image_url: { url: "data:image/png;base64,abc123" } },
        ],
      },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls[1].request?.items).toEqual([
    {
      type: "message",
      role: "user",
      content: [
        { type: "text", text: "describe this" },
        { type: "image", url: "data:image/png;base64,abc123" },
      ],
      contentShape: "parts",
    },
  ]);
});

test("codex responses preserve custom tools and history in canonical input", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      { role: "user", content: [{ type: "input_text", text: "apply this patch" }] },
      {
        type: "custom_tool_call",
        call_id: "call_patch_1",
        name: "apply_patch",
        input: "*** Begin Patch\n*** End Patch\n",
      },
      {
        type: "custom_tool_call_output",
        call_id: "call_patch_1",
        output: "Success.",
      },
      { role: "user", content: [{ type: "input_text", text: "what changed?" }] },
    ],
    tool_choice: { type: "custom", name: "apply_patch" },
    tools: [
      {
        type: "custom",
        name: "apply_patch",
        description: "Apply a patch.",
      },
    ],
  });

  expect(response.status).toBe(200);
  expect(testState.providerCalls[1].request?.tools).toEqual([
    {
      kind: "custom",
      name: "apply_patch",
      description: "Apply a patch.",
    },
  ]);
  expect(testState.providerCalls[1].request?.toolChoice).toEqual({
    kind: "custom",
    name: "apply_patch",
  });
  expect(testState.providerCalls[1].request?.items).toEqual([
    {
      type: "message",
      role: "user",
      content: [{ type: "text", text: "apply this patch" }],
      contentShape: "parts",
    },
    {
      type: "tool_call",
      callId: "call_patch_1",
      kind: "custom",
      name: "apply_patch",
      input: "*** Begin Patch\n*** End Patch\n",
    },
    {
      type: "tool_result",
      callId: "call_patch_1",
      kind: "custom",
      output: "Success.",
      outputShape: "string",
    },
    {
      type: "message",
      role: "user",
      content: [{ type: "text", text: "what changed?" }],
      contentShape: "parts",
    },
  ]);
});

test("codex responses serialize declared custom tool calls back to Responses custom items", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_provider_custom",
    usage: { input: 4, output: 2, totalTokens: 6 },
    content: [
      {
        type: "toolCall",
        id: "call_patch_2",
        name: "apply_patch",
        arguments: { input: "*** Begin Patch\n*** End Patch\n" },
      },
    ],
  };

  const response = await postResponses({
    model: "dari/routing",
    input: "patch a file",
    tools: [{ type: "custom", name: "apply_patch", description: "Apply a patch." }],
  });

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.output).toEqual([
    {
      type: "custom_tool_call",
      id: "call_patch_2",
      call_id: "call_patch_2",
      name: "apply_patch",
      input: "*** Begin Patch\n*** End Patch\n",
    },
  ]);
  await Bun.sleep(0);
  expect(testState.ingestPayloads[0].provider_call).toMatchObject({
    stop_reason: "tool_use",
    usage: { input_tokens: 4, output_tokens: 2, total_tokens: 6 },
  });
  expect(testState.ingestPayloads[0].tool_skill_events).toEqual([
    {
      event_type: "tool_call",
      tool_call_id: "call_patch_2",
      exchange_context_hash: expect.any(String),
      capability_id: "apply_patch",
      observed_name: "apply_patch",
      skill_version: null,
      evidence_source: "model_tool_call",
      ordinal: 0,
    },
  ]);
});

test("codex responses streaming emits Responses SSE frames", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "hel" };
      yield { type: "text_delta", contentIndex: 0, delta: "lo" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          usage: { input: 4, output: 2, cacheRead: 1, totalTokens: 7 },
          content: [{ type: "text", text: "hello" }],
        },
      };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    prompt_cache_key: "codex-stream-cache",
    input: "hello",
  });

  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toBe("text/event-stream");
  const text = await response.text();
  expect(text).toContain("event: response.created");
  expect(text).toContain("event: response.output_text.delta");
  expect(text).toContain('"delta":"hel"');
  expect(text).toContain("event: response.output_item.done");
  expect(text).toContain("event: response.completed");
  expect(text).toContain('"cached_tokens":1');
  const events = sseEvents(text);
  expect(events.map((event) => event.event)).toContain("response.output_item.added");
  expect(events.find((event) => event.event === "response.output_text.delta")?.data.output_index).toBe(0);
  expect(testState.providerCalls[1].sessionId).toBe("codex-stream-cache");
  await Bun.sleep(0);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0].provider_call).toMatchObject({
    stop_reason: "stop",
    usage: {
      input_tokens: 4,
      cache_read_tokens: 1,
      output_tokens: 2,
      total_tokens: 7,
    },
  });
  const loggedResponse = JSON.parse(String(testState.ingestPayloads[0].client_response_json));
  expect(loggedResponse.object).toBe("response");
  expect(loggedResponse.output[0]).toMatchObject({ type: "message", role: "assistant" });
});

test("codex responses streaming uses distinct output indexes for text and tools", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "Need a file." };
      yield {
        type: "toolcall_end",
        contentIndex: 1,
        toolCall: {
          id: "call_repo_after_text",
          name: "mcp__repo__read_file",
          arguments: { path: "README.md" },
        },
      };
      yield {
        type: "done",
        message: {
          stopReason: "toolUse",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [
            { type: "text", text: "Need a file." },
            {
              type: "toolCall",
              id: "call_repo_after_text",
              name: "mcp__repo__read_file",
              arguments: { path: "README.md" },
            },
          ],
        },
      };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: "read",
    tools: [
      {
        type: "namespace",
        name: "mcp__repo",
        tools: [{ type: "function", name: "read_file", parameters: { type: "object", properties: {} } }],
      },
    ],
  });

  expect(response.status).toBe(200);
  const events = sseEvents(await response.text());
  const added = events.filter((event) => event.event === "response.output_item.added");
  const done = events.filter((event) => event.event === "response.output_item.done");
  expect(added.map((event) => event.data.output_index)).toEqual([0, 1]);
  expect(done.map((event) => event.data.output_index)).toEqual([0, 1]);
  expect(done[0].data.item).toMatchObject({ type: "message", role: "assistant" });
  expect(done[1].data.item).toMatchObject({ type: "function_call", call_id: "call_repo_after_text" });
  await Bun.sleep(0);
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({
    source_protocol: "openai_responses",
    status: "completed",
    tool_skill_events: [
      {
        event_type: "tool_call",
        tool_call_id: "call_repo_after_text",
        capability_id: "mcp__repo.read_file",
        observed_name: "mcp__repo.read_file",
        evidence_source: "model_tool_call",
        ordinal: 1,
      },
    ],
  });
});

test("codex responses streaming maps flattened tool calls back to namespace items", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield {
        type: "toolcall_end",
        contentIndex: 0,
        toolCall: {
          id: "call_repo_1",
          name: "mcp__repo__read_file",
          arguments: { path: "README.md" },
        },
      };
      yield {
        type: "done",
        message: {
          stopReason: "toolUse",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [
            {
              type: "toolCall",
              id: "call_repo_1",
              name: "mcp__repo__read_file",
              arguments: { path: "README.md" },
            },
          ],
        },
      };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: "read",
    tools: [
      {
        type: "namespace",
        name: "mcp__repo",
        tools: [{ type: "function", name: "read_file", parameters: { type: "object", properties: {} } }],
      },
    ],
  });

  expect(response.status).toBe(200);
  const text = await response.text();
  expect(text).toContain('"type":"function_call"');
  expect(text).toContain('"call_id":"call_repo_1"');
  expect(text).toContain('"namespace":"mcp__repo"');
  expect(text).toContain('"name":"read_file"');
  expect(text).toContain('\\"path\\":\\"README.md\\"');
});

test("codex responses streaming serializes custom tool calls", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield {
        type: "toolcall_end",
        contentIndex: 0,
        toolCall: {
          id: "call_patch_stream",
          name: "apply_patch",
          arguments: { input: "*** Begin Patch\n*** End Patch\n" },
        },
      };
      yield {
        type: "done",
        message: {
          stopReason: "toolUse",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [
            {
              type: "toolCall",
              id: "call_patch_stream",
              name: "apply_patch",
              arguments: { input: "*** Begin Patch\n*** End Patch\n" },
            },
          ],
        },
      };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: "patch",
    tools: [{ type: "custom", name: "apply_patch", description: "Apply a patch." }],
  });

  expect(response.status).toBe(200);
  const text = await response.text();
  expect(text).toContain('"type":"custom_tool_call"');
  expect(text).toContain('"call_id":"call_patch_stream"');
  expect(text).toContain('"name":"apply_patch"');
  expect(text).toContain("Begin Patch");
});

test("codex responses streaming does not complete after provider error events", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "partial" };
      yield { type: "error", errorMessage: "provider failed" };
      yield {
        type: "done",
        message: {
          stopReason: "stop",
          usage: { input: 4, output: 2, totalTokens: 6 },
          content: [{ type: "text", text: "should not complete" }],
        },
      };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: "hello",
  });

  expect(response.status).toBe(200);
  const events = sseEvents(await response.text());
  expect(events.map((event) => event.event)).toContain("response.failed");
  expect(events.map((event) => event.event)).not.toContain("response.completed");
  await Bun.sleep(0);
  expect(testState.ingestPayloads[0].status).toBe("provider_error");
});

test("codex responses streaming maps done error stop reasons to failed terminal events", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "partial" };
      yield {
        type: "done",
        message: {
          stopReason: "error",
          errorMessage: "model rejected request",
          usage: { input: 4, output: 0, totalTokens: 4 },
          content: [],
        },
      };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: "hello",
  });

  expect(response.status).toBe(200);
  const events = sseEvents(await response.text());
  expect(events.map((event) => event.event)).toContain("response.failed");
  expect(events.map((event) => event.event)).not.toContain("response.completed");
  await Bun.sleep(0);
  expect(testState.ingestPayloads[0]).toMatchObject({ status: "provider_error", error_code: "provider_execution_failed" });
});

test("codex responses streaming emits failed terminal event when provider stream has no done", async () => {
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "partial" };
    })();

  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: "hello",
  });

  expect(response.status).toBe(200);
  const events = sseEvents(await response.text());
  expect(events.map((event) => event.event)).toContain("response.failed");
  expect(events.map((event) => event.event)).not.toContain("response.completed");
  await Bun.sleep(0);
  expect(testState.ingestPayloads[0]).toMatchObject({ status: "provider_error", error_code: "provider_execution_failed" });
});

test("codex managed client disconnect aborts upstream and bills the delivered estimate", async () => {
  let release: () => void = () => {};
  testState.streamEvents = () =>
    (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "partial" };
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      yield {
        type: "done",
        message: {
          responseId: "codex_managed_after_cancel",
          stopReason: "stop",
          usage: { input: 4, output: 2, cacheRead: 0, cacheWrite: 0, totalTokens: 6 },
          content: [{ type: "text", text: "partial-complete" }],
        },
      };
    })();

  const response = await postResponses({ model: "dari/routing", stream: true, input: "hello" });
  const reader = response.body!.getReader();
  await reader.read();
  await reader.cancel();
  await Bun.sleep(0);

  // Finalized at the disconnect: the provider's later terminal is never read.
  expect(testState.ingestPayloads).toHaveLength(1);
  expect(testState.ingestPayloads[0]).toMatchObject({ status: "aborted", error_code: "client_disconnected" });
  expect(testState.ingestPayloads[0].provider_call).toMatchObject({
    usage: { output_tokens: 1 },
  });
  expect(JSON.parse(String(testState.ingestPayloads[0].client_response_json))).toMatchObject({
    type: "dari.stream_partial",
    protocol: "openai_responses",
  });
  expect(testState.usageCalls).toHaveLength(1);
  expect(testState.usageCalls[0]).toMatchObject({ body: { usage_estimated: true, output_tokens: 1 } });
  release();
});

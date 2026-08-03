import { expect, test } from "bun:test";
import type {
  Api,
  AssistantMessage,
  AssistantMessageEvent,
  Context,
  Model,
  SimpleStreamOptions,
} from "@mupt-ai/pi-ai";

import {
  createDariRoutingPolicy,
  createPiRuntime,
  createRouter,
  encodeProviderContinuationState,
  type PiCredentialInput,
  type PiModelRegistry,
  type RouterCompletion,
  type RouterRequest,
} from "../src/index.js";
import { piContext } from "../src/pi_context.js";
import { piOptions } from "../src/pi_options.js";
import {
  decodeOpenAIReasoningSignature,
  encodeOpenAIReasoningSignature,
} from "../src/pi_reasoning_signature.js";

const OPENAI_ID = "openai/gpt-test";
const ANTHROPIC_ID = "anthropic/claude-test";
const SELECTOR_ID = "openai/selector-test";

const OPENAI_MODEL = piModel({
  id: "gpt-test",
  provider: "openai",
  api: "openai-responses",
  reasoning: true,
  input: ["text", "image"],
});
const ANTHROPIC_MODEL = piModel({
  id: "claude-test",
  provider: "anthropic",
  api: "anthropic-messages",
  reasoning: false,
  input: ["text"],
});
const SELECTOR_MODEL = piModel({
  id: "selector-test",
  provider: "openai",
  api: "openai-responses",
  reasoning: false,
  input: ["text"],
});

test("Pi runtime executes a declared model end to end without a custom executor", async () => {
  let context: Context | undefined;
  let streamOptions: SimpleStreamOptions | undefined;
  let patchedPayload: unknown;
  const credentials: PiCredentialInput[] = [];
  const registry = fakeRegistry([OPENAI_MODEL], {
    complete: async (model, nextContext, options) => {
      context = nextContext;
      streamOptions = options;
      patchedPayload = await options?.onPayload?.({
        input: [{ type: "input_image", image_url: "data:image/png;base64,YQ==" }],
        tools: [{ name: "lookup" }],
        text: {},
      }, model);
      return assistant(model, {
        content: [{ type: "text", text: "done" }],
        stopReason: "stop",
      });
    },
  });
  const runtime = await createPiRuntime({
    registry,
    apiKey: (input) => {
      credentials.push(input);
      return "test-key";
    },
    maxRetries: 0,
  });
  const declared = runtime.model(OPENAI_ID);
  const router = createRouter({
    models: [declared],
    runtime,
    policy: ({ candidates }) => ({
      model: candidates[0]!.id,
      reasoningEffort: "high",
      reason: "Use the configured model.",
    }),
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [
      { role: "system", content: "Be concise." },
      {
        role: "user",
        content: [
          { type: "text", text: "Look this up." },
          {
            type: "image_url",
            image_url: { url: "data:image/png;base64,YQ==", detail: "low" },
          },
        ],
      },
    ],
    tools: [{
      type: "function",
      function: {
        name: "lookup",
        description: "Look something up",
        parameters: { type: "object" },
        strict: true,
      },
    }],
    parallel_tool_calls: false,
    response_format: {
      type: "json_schema",
      json_schema: {
        name: "answer",
        schema: { type: "object" },
        strict: true,
      },
    },
    reasoning_effort: "high",
    prompt_cache_key: "conversation-1",
    user: "user-1",
  }));

  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({
    model: OPENAI_ID,
    choices: [{ message: { content: "done" } }],
  });
  expect(declared).toMatchObject({
    executor: "pi",
    provider: "openai",
    api: "openai-responses",
    reasoningEfforts: ["off", "minimal", "low", "medium", "high"],
    capabilities: {
      imageInput: true,
      toolUse: true,
      structuredOutput: true,
      streaming: true,
    },
  });
  expect(context).toMatchObject({
    systemPrompt: "Be concise.",
    messages: [{
      role: "user",
      content: [
        { type: "text", text: "Look this up." },
        { type: "image", data: "YQ==", mimeType: "image/png" },
      ],
    }],
    tools: [{ name: "lookup", description: "Look something up" }],
  });
  expect(streamOptions).toMatchObject({
    apiKey: "test-key",
    maxRetries: 0,
    reasoning: "high",
    sessionId: "conversation-1",
    responseFormat: {
      type: "json_schema",
      jsonSchema: { name: "answer", schema: { type: "object" }, strict: true },
    },
  });
  // No fork API other than anthropic-messages reads metadata, so none is
  // forwarded here; responseFormat maps natively instead of via onPayload.
  expect(streamOptions?.metadata).toBeUndefined();
  expect(patchedPayload).toEqual({
    input: [{
      type: "input_image",
      image_url: "data:image/png;base64,YQ==",
      detail: "low",
    }],
    tools: [{ name: "lookup", strict: true }],
    text: {},
    parallel_tool_calls: false,
  });
  expect(credentials).toEqual([{
    provider: "openai",
    model: OPENAI_ID,
    api: "openai-responses",
    purpose: "execution",
  }]);
});

test("Pi runtime translates provider streams into Anthropic SSE", async () => {
  let streamOptions: SimpleStreamOptions | undefined;
  const registry = fakeRegistry([ANTHROPIC_MODEL], {
    stream: (model, _context, options) => {
      streamOptions = options;
      const text = assistant(model, {
        content: [{ type: "text", text: "Checking" }],
        stopReason: "stop",
      });
      const withTool = assistant(model, {
        content: [
          { type: "text", text: "Checking" },
          { type: "toolCall", id: "call_1", name: "lookup", arguments: {} },
        ],
        stopReason: "toolUse",
      });
      return asyncEvents([
        { type: "start", partial: assistant(model) },
        { type: "text_start", contentIndex: 0, partial: text },
        { type: "text_delta", contentIndex: 0, delta: "Checking", partial: text },
        { type: "text_end", contentIndex: 0, content: "Checking", partial: text },
        { type: "toolcall_start", contentIndex: 1, partial: withTool },
        { type: "toolcall_delta", contentIndex: 1, delta: "{\"q\":", partial: withTool },
        { type: "toolcall_delta", contentIndex: 1, delta: "\"x\"}", partial: withTool },
        {
          type: "toolcall_end",
          contentIndex: 1,
          toolCall: { type: "toolCall", id: "call_1", name: "lookup", arguments: { q: "x" } },
          partial: withTool,
        },
        { type: "done", reason: "toolUse", message: withTool },
      ]);
    },
  });
  const runtime = await createPiRuntime({ registry, apiKey: "anthropic-key" });
  const router = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 128,
    messages: [{ role: "user", content: "Find it." }],
    tools: [{ name: "lookup", input_schema: { type: "object" } }],
    metadata: { user_id: "user-9" },
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(streamOptions).toMatchObject({
    apiKey: "anthropic-key",
    maxTokens: 128,
    metadata: { user_id: "user-9" },
  });
  expect(body).toContain('event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Checking"}}');
  expect(body).toContain('"type":"tool_use","id":"call_1","name":"lookup","input":{}');
  expect(body).toContain('"type":"input_json_delta","partial_json":"{\\"q\\":"');
  expect(body).toContain('event: message_stop\ndata: {"type":"message_stop"}');
});

test("Pi runtime reconciles output present only in a terminal stream message", async () => {
  const registry = fakeRegistry([OPENAI_MODEL], {
    stream: (model) => {
      const terminal = assistant(model, {
        content: [
          { type: "text", text: "terminal text" },
          { type: "toolCall", id: "call_terminal", name: "lookup", arguments: { q: "x" } },
        ],
        stopReason: "toolUse",
      });
      return asyncEvents([
        { type: "start", partial: assistant(model) },
        { type: "done", reason: "toolUse", message: terminal },
      ]);
    },
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"content":"terminal text"');
  expect(body).toContain('"id":"call_terminal"');
  expect(body).toContain("data: [DONE]");
});

test("Pi streams reasoning as OpenAI reasoning_content and reasoning_details", async () => {
  const thinkingPartial = assistant(OPENAI_MODEL, {
    content: [
      { type: "thinking", thinking: "Let me think.", thinkingSignature: JSON.stringify({ type: "reasoning", id: "rs_1", summary: [{ type: "summary_text", text: "Let me think." }], encrypted_content: "enc-openai" }) },
    ],
    stopReason: "stop",
  });
  const terminal = assistant(OPENAI_MODEL, {
    content: [
      { type: "thinking", thinking: "Let me think.", thinkingSignature: JSON.stringify({ type: "reasoning", id: "rs_1", summary: [{ type: "summary_text", text: "Let me think." }], encrypted_content: "enc-openai" }) },
      { type: "text", text: "Answer." },
    ],
    stopReason: "stop",
  });
  const registry = fakeRegistry([OPENAI_MODEL], {
    stream: (model) => asyncEvents([
      { type: "start", partial: assistant(model) },
      { type: "thinking_start", contentIndex: 0, partial: thinkingPartial },
      { type: "thinking_delta", contentIndex: 0, delta: "Let me think.", partial: thinkingPartial },
      { type: "thinking_end", contentIndex: 0, content: "Let me think.", partial: thinkingPartial },
      { type: "text_start", contentIndex: 1, partial: terminal },
      { type: "text_delta", contentIndex: 1, delta: "Answer.", partial: terminal },
      { type: "text_end", contentIndex: 1, content: "Answer.", partial: terminal },
      { type: "done", reason: "stop", message: terminal },
    ]),
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id, reasoningEffort: "high" }),
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "think and answer" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"reasoning_content":"Let me think."');
  expect(body).toContain('"type":"reasoning.encrypted"');
  expect(body).toContain('dari-pcs-v1.');
  expect(body).toContain('"content":"Answer."');
  expect(body).toContain("data: [DONE]");
});

test("Pi streams reasoning as Anthropic thinking and signature_delta", async () => {
  const thinkingPartial = assistant(ANTHROPIC_MODEL, {
    content: [
      { type: "thinking", thinking: "Let me think.", thinkingSignature: "anthropic-sig" },
    ],
    stopReason: "stop",
  });
  const terminal = assistant(ANTHROPIC_MODEL, {
    content: [
      { type: "thinking", thinking: "Let me think.", thinkingSignature: "anthropic-sig" },
      { type: "text", text: "Answer." },
    ],
    stopReason: "stop",
  });
  const registry = fakeRegistry([ANTHROPIC_MODEL], {
    stream: (model) => asyncEvents([
      { type: "start", partial: assistant(model) },
      { type: "thinking_start", contentIndex: 0, partial: thinkingPartial },
      { type: "thinking_delta", contentIndex: 0, delta: "Let me think.", partial: thinkingPartial },
      { type: "thinking_end", contentIndex: 0, content: "Let me think.", partial: thinkingPartial },
      { type: "text_start", contentIndex: 1, partial: terminal },
      { type: "text_delta", contentIndex: 1, delta: "Answer.", partial: terminal },
      { type: "text_end", contentIndex: 1, content: "Answer.", partial: terminal },
      { type: "done", reason: "stop", message: terminal },
    ]),
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 128,
    messages: [{ role: "user", content: "think and answer" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"type":"thinking","thinking":"","signature":""');
  expect(body).toContain('"type":"thinking_delta","thinking":"Let me think."');
  expect(body).toContain('"type":"signature_delta"');
  expect(body).toContain('"type":"text_delta","text":"Answer."');
  expect(body).toContain('event: message_stop');
});

test("Pi streams redacted thinking as redacted_thinking content blocks", async () => {
  const redactedPartial = assistant(ANTHROPIC_MODEL, {
    content: [
      { type: "thinking", thinking: "", thinkingSignature: "anthropic-redacted-sig", redacted: true },
    ],
    stopReason: "stop",
  });
  const terminal = assistant(ANTHROPIC_MODEL, {
    content: [
      { type: "thinking", thinking: "", thinkingSignature: "anthropic-redacted-sig", redacted: true },
      { type: "text", text: "Answer." },
    ],
    stopReason: "stop",
  });
  const registry = fakeRegistry([ANTHROPIC_MODEL], {
    stream: (model) => asyncEvents([
      { type: "start", partial: assistant(model) },
      { type: "thinking_start", contentIndex: 0, partial: redactedPartial },
      { type: "thinking_end", contentIndex: 0, content: "", partial: redactedPartial },
      { type: "text_start", contentIndex: 1, partial: terminal },
      { type: "text_delta", contentIndex: 1, delta: "Answer.", partial: terminal },
      { type: "text_end", contentIndex: 1, content: "Answer.", partial: terminal },
      { type: "done", reason: "stop", message: terminal },
    ]),
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 128,
    messages: [{ role: "user", content: "think and answer" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"type":"redacted_thinking"');
  expect(body).toContain('"type":"text_delta","text":"Answer."');
  expect(body).toContain('event: message_stop');
});

test("stream onStreamClose hook fires on successful stream completion", async () => {
  const registry = fakeRegistry([OPENAI_MODEL], {
    stream: (model) => asyncEvents([
      { type: "start", partial: assistant(model) },
      { type: "text_start", contentIndex: 0, partial: assistant(model, { content: [{ type: "text", text: "hi" }] }) },
      { type: "text_delta", contentIndex: 0, delta: "hi", partial: assistant(model, { content: [{ type: "text", text: "hi" }] }) },
      { type: "text_end", contentIndex: 0, content: "hi", partial: assistant(model, { content: [{ type: "text", text: "hi" }] }) },
      { type: "done", reason: "stop", message: assistant(model, { content: [{ type: "text", text: "hi" }] }) },
    ]),
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  let streamCloseCalled = false;
  let streamCloseCompletion: RouterCompletion | null = null;
  let streamCloseError: unknown = null;
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
    hooks: {
      onStreamClose: (completion, _selection, error) => {
        streamCloseCalled = true;
        streamCloseCompletion = completion;
        streamCloseError = error;
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  await response.text(); // consume the stream

  expect(streamCloseCalled).toBe(true);
  expect(streamCloseError).toBeNull();
  expect(streamCloseCompletion).toMatchObject({ finishReason: "stop" });
});

test("Pi stream aborts return cancellation errors instead of successful SSE", async () => {
  const aborted = assistant(OPENAI_MODEL, {
    stopReason: "aborted",
    errorMessage: "provider request aborted",
  });
  const eventSequences = [
    [{ type: "error", reason: "aborted", error: aborted }],
    [{ type: "done", reason: "aborted", message: aborted }],
  ] as unknown as AssistantMessageEvent[][];

  for (const events of eventSequences) {
    const registry = fakeRegistry([OPENAI_MODEL], {
      stream: () => asyncEvents(events),
    });
    const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
    const router = createRouter({
      models: [runtime.model(OPENAI_ID)],
      runtime,
      policy: ({ candidates }) => ({ model: candidates[0]!.id }),
    });

    const response = await router.fetch(jsonRequest("/v1/chat/completions", {
      model: "my-router",
      messages: [{ role: "user", content: "hello" }],
      stream: true,
    }));

    expect(response.status).toBe(499);
    expect(await response.json()).toMatchObject({
      error: { code: "request_cancelled" },
    });
  }
});

test("Dari policy uses the same Pi runtime for selector and model execution", async () => {
  const credentialPurposes: PiCredentialInput["purpose"][] = [];
  const calledModels: string[] = [];
  const registry = fakeRegistry([SELECTOR_MODEL, ANTHROPIC_MODEL], {
    complete: async (model) => {
      calledModels.push(model.id);
      if (model.id === "selector-test") {
        return assistant(model, {
          content: [{
            type: "text",
            text: JSON.stringify({
              selected_model: ANTHROPIC_ID,
              reasoning_effort: "off",
              reason: "The only eligible model.",
            }),
          }],
          stopReason: "stop",
        });
      }
      return assistant(model, {
        content: [{ type: "text", text: "final answer" }],
        stopReason: "stop",
      });
    },
  });
  const runtime = await createPiRuntime({
    registry,
    apiKey: (input) => {
      credentialPurposes.push(input.purpose);
      return `${input.provider}-key`;
    },
  });
  const policy = createDariRoutingPolicy({
    runtime,
    selectorModel: SELECTOR_ID,
    selectorContextWindowChars: 100_000,
  });
  const router = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    policy,
    runtime,
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({
    model: ANTHROPIC_ID,
    choices: [{ message: { content: "final answer" } }],
    router_selection: {
      selected_model: ANTHROPIC_ID,
      reasoning_effort: "off",
      reason: "The only eligible model.",
    },
  });
  expect(calledModels).toEqual(["selector-test", "claude-test"]);
  expect(credentialPurposes).toEqual(["selector", "execution"]);
});

test("Pi replays same-provider continuation and degrades cross-provider reasoning to text", async () => {
  let captured: Context | undefined;
  const continuation = {
    kind: "openai_reasoning" as const,
    source: { provider: "openai", api: "openai-responses", model: "gpt-test" },
    encryptedContent: "encrypted-openai-state",
    providerItemId: "rs_1",
  };
  const registry = fakeRegistry([OPENAI_MODEL, ANTHROPIC_MODEL], {
    complete: async (model, nextContext) => {
      captured = nextContext;
      return assistant(model, { content: [{ type: "text", text: "ok" }], stopReason: "stop" });
    },
  });
  const runtime = await createPiRuntime({
    registry,
    apiKey: () => "test-key",
    maxRetries: 0,
  });
  const openaiRouter = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id, reasoningEffort: "high", reason: "openai" }),
  });
  const anthropicRouter = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id, reasoningEffort: "off", reason: "anthropic" }),
  });
  const history = {
    model: "my-router",
    messages: [{
      role: "assistant",
      content: null,
      reasoning_content: "Inspect first.",
      reasoning_details: [{ type: "reasoning.encrypted", id: "rs_1", data: encodeProviderContinuationState(continuation) }],
    }],
  };

  // Same-provider: encrypted continuation is replayed as a thinking block.
  await openaiRouter.fetch(jsonRequest("/v1/chat/completions", history));
  const sameProviderAssistant = captured!.messages.find((message) => message.role === "assistant") as
    | { content: Array<Record<string, unknown>> }
    | undefined;
  expect(sameProviderAssistant?.content.some((part) => part.type === "thinking" && typeof part.thinkingSignature === "string" && part.thinkingSignature.includes("encrypted-openai-state"))).toBe(true);

  // Cross-provider: route to Anthropic; encrypted OpenAI state is not replayed.
  captured = undefined;
  await anthropicRouter.fetch(jsonRequest("/v1/chat/completions", history));
  const crossAssistant = captured!.messages.find((message) => message.role === "assistant") as
    | { content: Array<Record<string, unknown>> }
    | undefined;
  expect(crossAssistant?.content.some((part) => part.type === "thinking")).toBe(false);
  expect(crossAssistant?.content.some((part) => part.type === "text" && part.text === "Inspect first.")).toBe(true);
});

function fakeRegistry(
  models: Model<Api>[],
  implementations: {
    complete?: PiModelRegistry["completeSimple"];
    stream?: PiModelRegistry["streamSimple"];
  },
): PiModelRegistry {
  return {
    getModel: (provider, id) => models.find((model) =>
      model.provider === provider && model.id === id
    ),
    completeSimple: implementations.complete ?? (async (model) => assistant(model)),
    streamSimple: implementations.stream ?? ((model) => asyncEvents([
      { type: "start", partial: assistant(model) },
      { type: "done", reason: "stop", message: assistant(model) },
    ])),
  };
}

function piModel(overrides: Partial<Model<Api>> & Pick<Model<Api>, "id" | "provider" | "api">): Model<Api> {
  return {
    name: overrides.id,
    baseUrl: "https://provider.example/v1",
    reasoning: false,
    input: ["text"],
    cost: { input: 1, output: 1, cacheRead: 1, cacheWrite: 1 },
    contextWindow: 128_000,
    maxTokens: 16_384,
    ...overrides,
  };
}

function assistant(
  model: Model<Api>,
  overrides: Partial<AssistantMessage> = {},
): AssistantMessage {
  return {
    role: "assistant",
    content: [],
    api: model.api,
    provider: model.provider,
    model: model.id,
    usage: {
      input: 10,
      output: 5,
      cacheRead: 2,
      cacheWrite: 1,
      totalTokens: 15,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: "stop",
    timestamp: 1_785_283_200_000,
    ...overrides,
  };
}

function asyncEvents(events: AssistantMessageEvent[]): AsyncIterable<AssistantMessageEvent> {
  return {
    async *[Symbol.asyncIterator]() {
      yield* events;
    },
  };
}

function sseJsonFrames(body: string): Array<Record<string, unknown>> {
  return body
    .split("\n\n")
    .map((frame) => frame.replace(/^data: /, ""))
    .filter((data) => data.startsWith("{"))
    .map((data) => JSON.parse(data) as Record<string, unknown>);
}

function jsonRequest(path: string, body: unknown): Request {
  return new Request(`https://router.example${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

const GOOGLE_MODEL = piModel({
  id: "gemini-test",
  provider: "google",
  api: "google-generative-ai",
});
const VERTEX_MODEL = piModel({
  id: "vertex-test",
  provider: "google",
  api: "google-vertex",
});
const AZURE_MODEL = piModel({
  id: "azure-test",
  provider: "azure",
  api: "azure-openai-responses",
});
const BEDROCK_MODEL = piModel({
  id: "bedrock-test",
  provider: "amazon",
  api: "bedrock-converse-stream",
});
const COMPLETIONS_MODEL = piModel({
  id: "completions-test",
  provider: "openai",
  api: "openai-completions",
});

function routerRequest(overrides: Partial<RouterRequest> = {}): RouterRequest {
  return {
    protocol: "openai_chat_completions",
    requestedModel: "my-router",
    items: [{ type: "message", role: "user", content: [{ type: "text", text: "hi" }] }],
    tools: [],
    generation: {},
    stream: false,
    ...overrides,
  };
}

function piExecution(request: RouterRequest, model: Model<Api>) {
  return {
    request,
    candidate: { id: `${model.provider}/${model.id}`, provider: model.provider, api: model.api },
    reasoningEffort: "off" as const,
    signal: new AbortController().signal,
    purpose: "execution" as const,
  };
}

test("piOptions rejects options the fork hard-throws for, per API", async () => {
  const gated: Array<[Model<Api>, Partial<RouterRequest>]> = [
    [OPENAI_MODEL, { generation: { stop: ["END"] } }],
    [AZURE_MODEL, { generation: { stop: "END" } }],
    [ANTHROPIC_MODEL, { generation: { topP: 0.5 } }],
    [GOOGLE_MODEL, { toolChoice: { type: "tool", name: "lookup" } }],
    [VERTEX_MODEL, { toolChoice: { type: "tool", name: "lookup" } }],
    [BEDROCK_MODEL, { responseFormat: { type: "json_object" } }],
  ];
  for (const [model, overrides] of gated) {
    expect(
      piOptions({ apiKey: "test-key" }, piExecution(routerRequest(overrides), model), model),
    ).rejects.toMatchObject({
      name: "RouterFrameworkError",
      kind: "invalid_request",
      code: "pi_option_unsupported",
      message: expect.stringContaining(`'${model.api}'`),
    });
  }

  // The same combinations pass on APIs that support them natively.
  const stopOptions = await piOptions(
    { apiKey: "test-key" },
    piExecution(routerRequest({ generation: { stop: ["END"], topP: 0.5 } }), COMPLETIONS_MODEL),
    COMPLETIONS_MODEL,
  );
  expect(stopOptions).toMatchObject({ stop: ["END"], topP: 0.5 });
});

test("unsupported Pi options surface as 400s through the router", async () => {
  const registry = fakeRegistry([ANTHROPIC_MODEL], {});
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    top_p: 0.5,
  }));
  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    type: "error",
    error: { type: "invalid_request_error" },
  });
});

test("json_object degrades to a permissive schema on anthropic without payload patching", async () => {
  const options = await piOptions(
    { apiKey: "test-key" },
    piExecution(routerRequest({ responseFormat: { type: "json_object" } }), ANTHROPIC_MODEL),
    ANTHROPIC_MODEL,
  );
  expect(options.responseFormat).toEqual({
    type: "json_schema",
    jsonSchema: { name: "response", schema: { type: "object" } },
  });
  expect(options.onPayload).toBeUndefined();

  const schemaOptions = await piOptions(
    { apiKey: "test-key" },
    piExecution(
      routerRequest({
        responseFormat: { type: "json_schema", name: "answer", schema: { type: "object" } },
      }),
      ANTHROPIC_MODEL,
    ),
    ANTHROPIC_MODEL,
  );
  expect(schemaOptions.responseFormat).toEqual({
    type: "json_schema",
    jsonSchema: { name: "answer", schema: { type: "object" } },
  });
  expect(schemaOptions.onPayload).toBeUndefined();
});

test("started-but-unended thinking blocks reconcile from the terminal message", async () => {
  const terminal = assistant(ANTHROPIC_MODEL, {
    content: [
      { type: "thinking", thinking: "Let me think.", thinkingSignature: "anthropic-sig" },
      { type: "text", text: "Answer." },
    ],
    stopReason: "stop",
  });
  const registry = fakeRegistry([ANTHROPIC_MODEL], {
    stream: (model) => asyncEvents([
      { type: "start", partial: assistant(model) },
      { type: "thinking_start", contentIndex: 0, partial: terminal },
      { type: "thinking_delta", contentIndex: 0, delta: "Let me ", partial: terminal },
      // No thinking_end and no streamed text: the terminal message must
      // complete both blocks in order.
      { type: "done", reason: "stop", message: terminal },
    ]),
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(ANTHROPIC_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 128,
    messages: [{ role: "user", content: "think and answer" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).not.toContain("event: error");
  expect(body).toContain('"type":"thinking_delta","thinking":"Let me "');
  expect(body).toContain('"type":"thinking_delta","thinking":"think."');
  expect(body).toContain('"type":"signature_delta","signature":"dari-pcs-v1.');
  expect(body).toContain('"type":"text_delta","text":"Answer."');
  expect(body).toContain("event: message_stop");
});

test("invalid internally-built selector requests blame configuration, not the client", async () => {
  const registry = fakeRegistry([SELECTOR_MODEL], {});
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });

  expect(
    runtime.select({ model: SELECTOR_ID, messages: [] }),
  ).rejects.toMatchObject({
    name: "RouterFrameworkError",
    kind: "configuration",
    code: "pi_selector_request_invalid",
  });
});

test("replayed tool calls with empty-string arguments become empty objects", async () => {
  let captured: Context | undefined;
  const registry = fakeRegistry([OPENAI_MODEL], {
    complete: async (model, nextContext) => {
      captured = nextContext;
      return assistant(model, { content: [{ type: "text", text: "ok" }], stopReason: "stop" });
    },
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [
      { role: "user", content: "look it up" },
      {
        role: "assistant",
        content: null,
        tool_calls: [{ id: "call_1", type: "function", function: { name: "lookup", arguments: "" } }],
      },
      { role: "tool", tool_call_id: "call_1", content: "result" },
    ],
    tools: [{ type: "function", function: { name: "lookup", parameters: { type: "object" } } }],
  }));

  expect(response.status).toBe(200);
  const assistantMessage = captured!.messages.find((message) => message.role === "assistant") as
    | { content: Array<Record<string, unknown>> }
    | undefined;
  expect(assistantMessage?.content).toContainEqual({
    type: "toolCall",
    id: "call_1",
    name: "lookup",
    arguments: {},
  });
});

test("hosted tool history fails closed on non-Responses APIs and forwards on Responses", () => {
  const payload = { type: "web_search_call", id: "ws_1", status: "completed" };
  const request = routerRequest({
    items: [
      { type: "message", role: "user", content: [{ type: "text", text: "search please" }] },
      {
        type: "hosted_tool_call",
        id: "ws_1",
        tool: "web_search",
        providerType: "web_search_call",
        status: "completed",
        payload,
      },
      { type: "message", role: "user", content: [{ type: "text", text: "and then?" }] },
    ],
  });

  // Anthropic Messages cannot represent the hosted call: dropping it would
  // silently lose a conversation turn, so the input path fails closed like
  // the Anthropic response serialization does.
  let error: unknown;
  try {
    piContext(request, ANTHROPIC_MODEL);
  } catch (caught) {
    error = caught;
  }
  expect(error).toMatchObject({
    name: "RouterFrameworkError",
    kind: "configuration",
    code: "hosted_tool_call_unrepresentable",
  });

  // OpenAI Responses replays it as a provider item.
  const context = piContext(request, OPENAI_MODEL);
  const assistantMessage = context.messages.find((message) => message.role === "assistant") as
    | { content: Array<Record<string, unknown>> }
    | undefined;
  expect(assistantMessage?.content).toContainEqual({ type: "providerItem", item: payload });
});

test("hosted web_search executions round-trip from Pi output through the OpenAI wire", async () => {
  const payload = {
    type: "web_search_call",
    id: "ws_1",
    status: "completed",
    action: { type: "search", query: "dari router" },
  };
  const contexts: Context[] = [];
  const registry = fakeRegistry([OPENAI_MODEL], {
    complete: async (model, nextContext) => {
      contexts.push(nextContext);
      return assistant(model, {
        content: [
          { type: "text", text: "Searching." },
          { type: "providerItem", item: payload },
        ] as unknown as AssistantMessage["content"],
        stopReason: "stop",
      });
    },
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const first = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "search please" }],
  }));
  expect(first.status).toBe(200);
  const body = await first.json() as { choices: Array<{ message: Record<string, unknown> }> };
  const message = body.choices[0]!.message;
  expect(message.content).toBe("Searching.");
  const calls = message.tool_calls as Array<{
    id: string;
    type: string;
    function: { name: string; arguments: string };
  }>;
  expect(calls).toHaveLength(1);
  expect(calls[0]).toMatchObject({
    id: "ws_1",
    type: "function",
    function: { name: "web_search" },
  });
  expect(JSON.parse(calls[0]!.function.arguments)).toEqual(payload);

  const replay = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [
      { role: "user", content: "search please" },
      { role: "assistant", content: message.content, tool_calls: calls },
      { role: "user", content: "and then?" },
    ],
  }));
  expect(replay.status).toBe(200);
  const replayedAssistant = contexts[1]!.messages.find((item) => item.role === "assistant") as
    | { content: Array<Record<string, unknown>> }
    | undefined;
  expect(replayedAssistant?.content).toEqual([
    { type: "text", text: "Searching." },
    { type: "providerItem", item: payload },
  ]);
});

test("streamed hosted web_search executions surface as complete OpenAI tool-call chunks", async () => {
  const payload = { type: "web_search_call", id: "ws_2", status: "completed" };
  const registry = fakeRegistry([OPENAI_MODEL], {
    stream: (model) => {
      const message = assistant(model, {
        content: [
          { type: "text", text: "Looking." },
          { type: "providerItem", item: payload },
        ] as unknown as AssistantMessage["content"],
        stopReason: "stop",
      });
      return asyncEvents([
        { type: "start", partial: assistant(model) },
        { type: "text_start", contentIndex: 0, partial: message },
        { type: "text_delta", contentIndex: 0, delta: "Looking.", partial: message },
        { type: "text_end", contentIndex: 0, content: "Looking.", partial: message },
        { type: "done", reason: "stop", message },
      ]);
    },
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "search please" }],
    stream: true,
  }));
  expect(response.status).toBe(200);
  const chunks = sseJsonFrames(await response.text());
  const toolDeltas = chunks.flatMap((chunk) => {
    const choices = chunk.choices as Array<{ delta?: { tool_calls?: unknown[] } }> | undefined;
    return choices?.[0]?.delta?.tool_calls ?? [];
  });
  expect(toolDeltas).toEqual([{
    index: 0,
    id: "ws_2",
    type: "function",
    function: { name: "web_search", arguments: JSON.stringify(payload) },
  }]);
});

test("streamed hosted web_search executions fail closed on the Anthropic protocol", async () => {
  const registry = fakeRegistry([OPENAI_MODEL], {
    stream: (model) => {
      const message = assistant(model, {
        content: [
          { type: "providerItem", item: { type: "web_search_call", id: "ws_3", status: "completed" } },
        ] as unknown as AssistantMessage["content"],
        stopReason: "stop",
      });
      return asyncEvents([
        { type: "start", partial: assistant(model) },
        { type: "done", reason: "stop", message },
      ]);
    },
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 128,
    messages: [{ role: "user", content: "search please" }],
    stream: true,
  }));
  const body = await response.text();
  expect(body).toContain("event: error");
  expect(body).toContain("not representable on the anthropic_messages protocol");
});

test("unsupported Pi provider items fail closed instead of being dropped", async () => {
  const registry = fakeRegistry([OPENAI_MODEL], {
    complete: async (model) => assistant(model, {
      content: [
        { type: "providerItem", item: { type: "file_search_call", id: "fs_1" } },
      ] as unknown as AssistantMessage["content"],
      stopReason: "stop",
    }),
  });
  const runtime = await createPiRuntime({ registry, apiKey: "test-key" });
  const router = createRouter({
    models: [runtime.model(OPENAI_ID)],
    runtime,
    policy: ({ candidates }) => ({ model: candidates[0]!.id }),
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "search please" }],
  }));
  expect(response.status).toBe(502);
  expect(await response.json()).toMatchObject({
    error: {
      code: "pi_hosted_tool_unsupported",
      message: expect.stringContaining("file_search_call"),
    },
  });
});

test("the openai reasoning signature codec round-trips", () => {
  const encoded = encodeOpenAIReasoningSignature({
    id: "rs_1",
    summary: ["First pass."],
    content: ["Deeper detail."],
    encryptedContent: "enc-blob",
  });
  expect(JSON.parse(encoded)).toEqual({
    type: "reasoning",
    id: "rs_1",
    summary: [{ type: "summary_text", text: "First pass." }],
    content: [{ type: "reasoning_text", text: "Deeper detail." }],
    encrypted_content: "enc-blob",
  });
  expect(decodeOpenAIReasoningSignature(encoded)).toEqual({
    id: "rs_1",
    encryptedContent: "enc-blob",
  });
  expect(decodeOpenAIReasoningSignature("not json")).toBeNull();
  expect(decodeOpenAIReasoningSignature('{"type":"other"}')).toBeNull();
});

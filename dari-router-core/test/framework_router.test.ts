import { expect, test } from "bun:test";

import { encodeProviderContinuationState } from "../src/continuation_state.js";
import { openAIChatRequest } from "../src/protocol_openai_chat.js";
import { anthropicRequest } from "../src/protocol_anthropic.js";
import {
  createRouter,
  RouterFrameworkError,
  type LeaseStore,
  type RouterCompletion,
  type RouterExecutor,
  type RouterExecutorInput,
  type RouterLease,
  type RouterModel,
  type RouterStreamEvent,
  type RoutingPolicyInput,
} from "../src/index.js";

const BASIC = "basic/model";
const RICH = "rich/model";

const BASIC_MODEL: RouterModel = {
  id: BASIC,
  executor: "mock",
  reasoningEfforts: ["off"],
};

const RICH_MODEL: RouterModel = {
  id: RICH,
  executor: "mock",
  reasoningEfforts: ["off", "high"],
  defaultReasoningEffort: "high",
  capabilities: {
    imageInput: true,
    toolUse: true,
    structuredOutput: true,
    streaming: true,
  },
};

const FALLBACK_MODEL: RouterModel = {
  id: "fallback/model",
  executor: "fallback-mock",
  provider: "fallback",
  api: "fallback",
  reasoningEfforts: ["high"],
};

const FALLBACK_LOW_MODEL: RouterModel = {
  ...FALLBACK_MODEL,
  reasoningEfforts: ["low"],
  defaultReasoningEffort: "low",
  capabilities: { streaming: true },
};

function textExecutor(text: string): RouterExecutor {
  return {
    execute: () => ({
      type: "complete",
      output: { content: [{ type: "text", text }], finishReason: "stop" },
    }),
  };
}

function servedModel(response: Response): string {
  return response.headers.get("X-Router-Selected-Model")!;
}

function jsonRequest(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Request {
  return new Request(`https://router.example${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    ...(signal === undefined ? {} : { signal }),
  });
}

function asyncEvents(events: readonly RouterStreamEvent[]): AsyncIterable<RouterStreamEvent> {
  return {
    async *[Symbol.asyncIterator]() {
      yield* events;
    },
  };
}

test("OpenAI and Anthropic requests share policy and executor boundaries", async () => {
  const policyInputs: RoutingPolicyInput[] = [];
  const executorInputs: RouterExecutorInput[] = [];
  const router = createRouter({
    models: [RICH_MODEL],
    policy: (input) => {
      policyInputs.push(input);
      return { model: RICH, reasoningEffort: "high", reason: "test policy" };
    },
    executors: {
      mock: {
        execute(input) {
          executorInputs.push(input);
          return {
            type: "complete",
            output: {
              content: [
                { type: "text", text: `hello from ${input.request.protocol}` },
                { type: "tool_call", id: "call_1", name: "lookup", arguments: { id: 1 } },
              ],
              finishReason: "tool_calls",
              usage: { inputTokens: 10, outputTokens: 4, totalTokens: 14 },
            },
          };
        },
      },
    },
    generateId: () => "fixed-id",
  });

  const openAIResponse = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    tools: [{ type: "function", function: { name: "lookup", parameters: { type: "object" } } }],
  }));
  expect(openAIResponse.status).toBe(200);
  expect(openAIResponse.headers.get("X-Router-Selected-Model")).toBe(RICH);
  expect(openAIResponse.headers.get("X-Router-Reasoning-Effort")).toBe("high");
  expect(await openAIResponse.json()).toMatchObject({
    id: "chatcmpl-fixed-id",
    object: "chat.completion",
    model: RICH,
    choices: [{
      message: {
        role: "assistant",
        content: "hello from openai_chat_completions",
        tool_calls: [{
          id: "call_1",
          type: "function",
          function: { name: "lookup", arguments: "{\"id\":1}" },
        }],
      },
      finish_reason: "tool_calls",
    }],
    usage: { prompt_tokens: 10, completion_tokens: 4, total_tokens: 14 },
    dari_routing: {
      requested_model: "my-router",
      selected_model: RICH,
      reasoning_effort: "high",
      reason: "test policy",
    },
  });

  const anthropicResponse = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 128,
    messages: [{ role: "user", content: "hello" }],
    tools: [{ name: "lookup", input_schema: { type: "object" } }],
  }));
  expect(anthropicResponse.status).toBe(200);
  expect(await anthropicResponse.json()).toMatchObject({
    id: "msg_fixed-id",
    type: "message",
    role: "assistant",
    model: RICH,
    content: [
      { type: "text", text: "hello from anthropic_messages" },
      { type: "tool_use", id: "call_1", name: "lookup", input: { id: 1 } },
    ],
    stop_reason: "tool_use",
    usage: { input_tokens: 10, output_tokens: 4 },
    dari_routing: {
      requested_model: "my-router",
      selected_model: RICH,
      reasoning_effort: "high",
      reason: "test policy",
    },
  });

  expect(policyInputs.map((input) => input.request.protocol)).toEqual([
    "openai_chat_completions",
    "anthropic_messages",
  ]);
  expect(executorInputs.map((input) => ({
    protocol: input.request.protocol,
    model: input.model.id,
    effort: input.decision.reasoningEffort,
  }))).toEqual([
    { protocol: "openai_chat_completions", model: RICH, effort: "high" },
    { protocol: "anthropic_messages", model: RICH, effort: "high" },
  ]);
});

test("OpenAI usage with cache tokens keeps prompt + completion equal to total", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "complete",
          output: {
            content: [{ type: "text", text: "cached" }],
            finishReason: "stop",
            // Upstream totals count cache fields on their own terms (here the
            // total excludes the separate cache counts). On the OpenAI wire,
            // cached tokens are part of prompt_tokens and total_tokens must
            // equal prompt_tokens + completion_tokens.
            usage: {
              inputTokens: 10,
              outputTokens: 4,
              cacheReadTokens: 90,
              cacheWriteTokens: 6,
              totalTokens: 14,
            },
          },
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.usage).toEqual({
    prompt_tokens: 106,
    completion_tokens: 4,
    total_tokens: 110,
    prompt_tokens_details: { cached_tokens: 90, cache_write_tokens: 6 },
  });
});

test("eligibility filters candidates before policy selection", async () => {
  let candidateIds: string[] = [];
  const router = createRouter({
    models: [BASIC_MODEL, RICH_MODEL],
    policy: ({ candidates }) => {
      candidateIds = candidates.map((candidate) => candidate.id);
      return { model: candidates[0]!.id };
    },
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "hello" },
            {
              type: "finish",
              finishReason: "stop",
              usage: { inputTokens: 3, outputTokens: 1 },
            },
          ]),
        }),
      },
    },
    generateId: () => "stream-id",
  });

  const response = await router.fetch(jsonRequest("/chat/completions", {
    model: "my-router",
    messages: [{
      role: "user",
      content: [{
        type: "image_url",
        image_url: { url: "https://example.com/image.png" },
      }],
    }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(candidateIds).toEqual([RICH]);
  expect(body).toContain('"delta":{"role":"assistant"}');
  expect(body).toContain('"delta":{"content":"hello"}');
  expect(body).toContain('"finish_reason":"stop"');
  expect(body).toContain('"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}');
  expect(body.endsWith("data: [DONE]\n\n")).toBe(true);
});

test("OpenAI streaming maps content-block indexes to tool-call indexes", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "Checking..." },
            { type: "tool_call_start", index: 1, id: "call_1", name: "lookup" },
            { type: "tool_call_delta", index: 1, delta: "{\"id\":1}" },
            { type: "tool_call_end", index: 1 },
            { type: "finish", finishReason: "tool_calls" },
          ]),
        }),
      },
    },
    generateId: () => "stream-id",
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(body).toContain('"delta":{"content":"Checking..."}');
  expect(body).toContain('"tool_calls":[{"index":0,"id":"call_1"');
  expect(body).toContain('"tool_calls":[{"index":0,"function":{"arguments":"{\\"id\\":1}"}}]');
  expect(body).toContain('"finish_reason":"tool_calls"');
  expect(body).not.toContain('"error"');
});

test("OpenAI streaming serializes hosted tool-call events as complete tool calls", async () => {
  const payload = { type: "web_search_call", id: "ws_1", status: "completed" };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            {
              type: "hosted_tool_call",
              index: 0,
              id: "ws_1",
              tool: "web_search",
              providerType: "web_search_call",
              status: "completed",
              payload,
            },
            { type: "tool_call_start", index: 1, id: "call_1", name: "lookup" },
            { type: "tool_call_delta", index: 1, delta: "{}" },
            { type: "tool_call_end", index: 1 },
            { type: "finish", finishReason: "tool_calls" },
          ]),
        }),
      },
    },
    generateId: () => "stream-id",
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(body).toContain(
    `"tool_calls":[{"index":0,"id":"ws_1","type":"function","function":{"name":"web_search","arguments":${JSON.stringify(JSON.stringify(payload))}}}]`,
  );
  expect(body).toContain('"tool_calls":[{"index":1,"id":"call_1"');
  expect(body).toContain('"finish_reason":"tool_calls"');
  expect(body).not.toContain('"error"');
});

test("malformed hosted tool-call stream events fail the stream contract", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "hi" },
            {
              type: "hosted_tool_call",
              index: 1,
              id: "ws_1",
              tool: "web_search",
              providerType: "web_search_call",
              payload: null,
            } as unknown as RouterStreamEvent,
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
    generateId: () => "stream-id",
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(body).toContain("Executor hosted tool calls require id, tool, providerType, and payload.");
  expect(body).toContain('"code":"stream_invalid"');
});

test("Anthropic streaming translates tool events and terminal usage", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "Checking..." },
            { type: "tool_call_start", index: 1, id: "call_1", name: "lookup" },
            { type: "tool_call_delta", index: 1, delta: "{\"id\":" },
            { type: "tool_call_delta", index: 1, delta: "1}" },
            { type: "tool_call_end", index: 1 },
            { type: "text_delta", index: 0, delta: "Done." },
            {
              type: "finish",
              finishReason: "tool_calls",
              usage: { inputTokens: 8, outputTokens: 3 },
            },
          ]),
        }),
      },
    },
    generateId: () => "stream-id",
  });

  const response = await router.fetch(jsonRequest("/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain("event: message_start");
  const textStop = body.indexOf('"type":"content_block_stop","index":0');
  const toolStart = body.indexOf('"type":"content_block_start","index":1');
  expect(textStop).toBeGreaterThan(0);
  expect(toolStart).toBeGreaterThan(textStop);
  expect(body).toContain('"content_block":{"type":"tool_use","id":"call_1","name":"lookup","input":{}}');
  expect(body).toContain('"type":"content_block_start","index":2,"content_block":{"type":"text","text":""}');
  expect(body).toContain('"type":"content_block_delta","index":2,"delta":{"type":"text_delta","text":"Done."}');
  expect(body).toContain('"delta":{"type":"input_json_delta","partial_json":"{\\"id\\":"}');
  expect(body).toContain('"stop_reason":"tool_use"');
  expect(body).toContain('"usage":{"input_tokens":8,"output_tokens":3}');
  expect(body.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);
});

test("Anthropic streaming serializes overlapping tool calls into sequential blocks", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "tool_call_start", index: 3, id: "call_1", name: "first" },
            { type: "tool_call_start", index: 7, id: "call_2", name: "second" },
            { type: "tool_call_delta", index: 7, delta: "{\"second\":true}" },
            { type: "tool_call_delta", index: 3, delta: "{\"first\":true}" },
            { type: "tool_call_end", index: 7 },
            { type: "tool_call_end", index: 3 },
            { type: "finish", finishReason: "tool_calls" },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "call both" }],
    stream: true,
  }));
  const body = await response.text();
  const firstStop = body.indexOf('"type":"content_block_stop","index":0');
  const secondStart = body.indexOf('"type":"content_block_start","index":1');

  expect(response.status).toBe(200);
  expect(body).not.toContain('event: error');
  expect(body).toContain('"id":"call_1","name":"first"');
  expect(body).toContain('"id":"call_2","name":"second"');
  expect(secondStart).toBeGreaterThan(firstStop);
  expect(body.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);
});

test("Anthropic streaming preserves queued tool calls that reuse an ended index", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "tool_call_start", index: 3, id: "active", name: "active" },
            { type: "tool_call_start", index: 7, id: "call_1", name: "first" },
            { type: "tool_call_delta", index: 7, delta: "{\"first\":true}" },
            { type: "tool_call_end", index: 7 },
            { type: "tool_call_start", index: 7, id: "call_2", name: "second" },
            { type: "tool_call_delta", index: 7, delta: "{\"second\":true}" },
            { type: "tool_call_end", index: 7 },
            { type: "tool_call_end", index: 3 },
            { type: "finish", finishReason: "tool_calls" },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "call all" }],
    stream: true,
  }));
  const body = await response.text();
  const firstStart = body.indexOf('"id":"call_1","name":"first"');
  const secondStart = body.indexOf('"id":"call_2","name":"second"');

  expect(response.status).toBe(200);
  expect(body).not.toContain("event: error");
  expect(firstStart).toBeGreaterThan(0);
  expect(secondStart).toBeGreaterThan(firstStart);
  expect(body).toContain('"partial_json":"{\\"first\\":true}"');
  expect(body).toContain('"partial_json":"{\\"second\\":true}"');
  expect(body.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);
});

test("configuration, eligibility, policy, and executor failures are explicit", async () => {
  expect(() => createRouter({
    models: [],
    policy: () => ({ model: BASIC }),
    executors: {},
  })).toThrow(RouterFrameworkError);

  const noEligible = createRouter({
    models: [BASIC_MODEL],
    policy: () => ({ model: BASIC }),
    executors: { mock: { execute: () => { throw new Error("must not execute"); } } },
  });
  const noEligibleResponse = await noEligible.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    response_format: { type: "json_object" },
  }));
  expect(noEligibleResponse.status).toBe(400);
  expect(await noEligibleResponse.json()).toMatchObject({
    error: { code: "no_eligible_models", type: "invalid_request_error" },
  });

  const invalidPolicy = createRouter({
    models: [BASIC_MODEL],
    policy: () => ({ model: "missing/model" }),
    executors: { mock: { execute: () => { throw new Error("must not execute"); } } },
  });
  const policyResponse = await invalidPolicy.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
  }));
  expect(policyResponse.status).toBe(502);
  expect(await policyResponse.json()).toMatchObject({
    type: "error",
    error: { type: "api_error", message: "Routing policy selected unconfigured or ineligible model 'missing/model'." },
  });

  const failedExecutor = createRouter({
    models: [BASIC_MODEL],
    policy: () => ({ model: BASIC }),
    executors: { mock: { execute: () => { throw new Error("upstream unavailable"); } } },
  });
  const executorResponse = await failedExecutor.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));
  expect(executorResponse.status).toBe(502);
  expect(await executorResponse.json()).toMatchObject({
    error: { code: "executor_setup_failed", message: "upstream unavailable" },
  });

  const notFoundResponse = await failedExecutor.fetch(jsonRequest("/v1/responses", {}));
  expect(notFoundResponse.status).toBe(404);
});

test("empty and pre-output failed streams return normal HTTP errors", async () => {
  const emptyExecutor: RouterExecutor = {
    execute: () => ({
      type: "stream",
      events: asyncEvents([]),
    }),
  };
  const emptyRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: { mock: emptyExecutor },
  });
  const emptyResponse = await emptyRouter.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  expect(emptyResponse.status).toBe(502);
  expect(await emptyResponse.json()).toMatchObject({ error: { code: "stream_empty" } });

  const failedRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            async *[Symbol.asyncIterator]() {
              throw new Error("stream connection failed");
            },
          },
        }),
      },
    },
  });
  const failedResponse = await failedRouter.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  expect(failedResponse.status).toBe(502);
  expect(await failedResponse.json()).toMatchObject({
    error: { type: "api_error", message: "stream connection failed" },
  });
});

test("finish-only streams represent successful empty assistant replies", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([{
            type: "finish",
            finishReason: "stop",
            usage: { inputTokens: 4, outputTokens: 0 },
          }]),
        }),
      },
    },
  });

  const openAIResponse = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const openAIBody = await openAIResponse.text();
  expect(openAIResponse.status).toBe(200);
  expect(openAIBody).toContain('"finish_reason":"stop"');
  expect(openAIBody.endsWith("data: [DONE]\n\n")).toBe(true);

  const anthropicResponse = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const anthropicBody = await anthropicResponse.text();
  expect(anthropicResponse.status).toBe(200);
  expect(anthropicBody).toContain('"stop_reason":"end_turn"');
  expect(anthropicBody).not.toContain("content_block_start");
  expect(anthropicBody.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);
});

test("invalid first stream events return HTTP errors and close the iterator", async () => {
  const firstEvents: RouterStreamEvent[] = [
    { type: "text_delta", index: 0, delta: "" },
    { type: "tool_call_delta", index: 0, delta: "{}" },
    {
      type: "tool_call_start",
      index: 0,
      id: 42,
      name: "lookup",
    } as unknown as RouterStreamEvent,
  ];
  for (const firstEvent of firstEvents) {
    let iteratorClosed = false;
    const router = createRouter({
      models: [RICH_MODEL],
      policy: () => ({ model: RICH }),
      executors: {
        mock: {
          execute: () => ({
            type: "stream",
            events: {
              async *[Symbol.asyncIterator]() {
                try {
                  yield firstEvent;
                } finally {
                  iteratorClosed = true;
                }
              },
            },
          }),
        },
      },
    });

    const response = await router.fetch(jsonRequest("/v1/chat/completions", {
      model: "my-router",
      messages: [{ role: "user", content: "hello" }],
      stream: true,
    }));

    expect(response.status).toBe(502);
    expect(response.headers.get("Content-Type")).toContain("application/json");
    expect(iteratorClosed).toBe(true);
  }
});

test("request-body cancellation is not reported as invalid JSON", async () => {
  const requestController = new AbortController();
  let policyCalled = false;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalled = true;
      return { model: RICH };
    },
    executors: {
      mock: {
        execute: () => {
          throw new Error("executor must not run");
        },
      },
    },
  });
  const request = jsonRequest("/v1/chat/completions", {}, requestController.signal);
  Object.defineProperty(request, "json", {
    value: async () => {
      requestController.abort("client disconnected");
      throw new DOMException("body read aborted", "AbortError");
    },
  });

  const response = await router.fetch(request);

  expect(response.status).toBe(499);
  expect(await response.json()).toMatchObject({
    error: { code: "request_cancelled" },
  });
  expect(policyCalled).toBe(false);
});

test("early stream setup failures close the executor iterator", async () => {
  const requestController = new AbortController();
  let abortedIteratorClosed = false;
  let abortedIteratorRead = false;
  const abortedRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => {
          requestController.abort("client disconnected");
          return {
            type: "stream",
            events: {
              [Symbol.asyncIterator]() {
                return {
                  async next() {
                    abortedIteratorRead = true;
                    return { done: false as const, value: { type: "text_delta" as const, index: 0, delta: "hello" } };
                  },
                  async return() {
                    abortedIteratorClosed = true;
                    return { done: true as const, value: undefined };
                  },
                };
              },
            },
          };
        },
      },
    },
  });

  const abortedResponse = await abortedRouter.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }, requestController.signal));
  expect(abortedResponse.status).toBe(499);
  expect(abortedIteratorRead).toBe(false);
  expect(abortedIteratorClosed).toBe(true);

  let idFailureIteratorClosed = false;
  const idFailureRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            [Symbol.asyncIterator]() {
              return {
                async next() {
                  return { done: false as const, value: { type: "text_delta" as const, index: 0, delta: "hello" } };
                },
                async return() {
                  idFailureIteratorClosed = true;
                  return { done: true as const, value: undefined };
                },
              };
            },
          },
        }),
      },
    },
    generateId: () => "",
  });

  const idFailureResponse = await idFailureRouter.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  expect(idFailureResponse.status).toBe(500);
  expect(await idFailureResponse.json()).toMatchObject({
    error: { code: "id_generator_invalid" },
  });
  expect(idFailureIteratorClosed).toBe(true);
});

test("request cancellation remains connected for the lifetime of a stream", async () => {
  const requestController = new AbortController();
  let executorSignal: AbortSignal | undefined;
  let iteratorClosed = false;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: (input) => {
          executorSignal = input.signal;
          return {
            type: "stream",
            events: {
              async *[Symbol.asyncIterator]() {
                try {
                  yield { type: "text_delta", index: 0, delta: "hello" } as const;
                  await new Promise<void>((resolve) => {
                    if (input.signal.aborted) resolve();
                    else input.signal.addEventListener("abort", () => resolve(), { once: true });
                  });
                } finally {
                  iteratorClosed = true;
                }
              },
            },
          };
        },
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }, requestController.signal));
  expect(response.status).toBe(200);
  const bodyPromise = response.text();
  requestController.abort("client disconnected");
  const body = await bodyPromise;

  expect(executorSignal?.aborted).toBe(true);
  expect(body).not.toContain("data: [DONE]");
  expect(iteratorClosed).toBe(true);
});

test("completion validation rejects malformed content and usage", async () => {
  const outputs = [
    {
      content: [{ type: "text", text: "hello" }],
      finishReason: "stop",
      usage: { inputTokens: 1.5, outputTokens: 1 },
    },
    {
      content: [null],
      finishReason: "stop",
    },
    {
      content: [{ type: "text", text: "hello" }],
      finishReason: "invalid",
    },
  ] as unknown as RouterCompletion[];

  for (const output of outputs) {
    const router = createRouter({
      models: [BASIC_MODEL],
      policy: () => ({ model: BASIC }),
      executors: {
        mock: {
          execute: () => ({ type: "complete", output }),
        },
      },
    });
    const response = await router.fetch(jsonRequest("/v1/chat/completions", {
      model: "my-router",
      messages: [{ role: "user", content: "hello" }],
    }));

    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({
      error: { code: "executor_output_invalid" },
    });
  }
});

test("lease short-circuit serves the same model without calling the policy", async () => {
  let policyCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, BASIC_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 2 };
    },
    executors: { mock: textExecutor("hi") },
  });

  const baseBody = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "conversation-1" };

  // Turn 1: policy is called and commits a 2-turn lease.
  const first = await router.fetch(jsonRequest("/v1/chat/completions", baseBody));
  expect(policyCalls).toBe(1);
  expect(servedModel(first)).toBe(RICH);

  // Turn 2: lease short-circuits, policy is NOT called.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", baseBody));
  expect(policyCalls).toBe(1);
  expect(servedModel(second)).toBe(RICH);

  // Turn 3: lease still has 1 remaining (served, then expired).
  const third = await router.fetch(jsonRequest("/v1/chat/completions", baseBody));
  expect(policyCalls).toBe(1);
  expect(servedModel(third)).toBe(RICH);

  // Turn 4: lease expired, policy is called again.
  const fourth = await router.fetch(jsonRequest("/v1/chat/completions", baseBody));
  expect(policyCalls).toBe(2);
  expect(servedModel(fourth)).toBe(RICH);
});

test("select inspection does not consume or commit leases", async () => {
  let policyCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: { mock: textExecutor("hi") },
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "conv-inspect" };
  const request = { ...openAIChatRequest(body), stream: false };

  // Inspecting via select() must not commit a lease...
  await router.select(request, new AbortController().signal);
  await router.select(request, new AbortController().signal);

  // ...so a later fetch still calls the policy (no lease short-circuit).
  const response = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(policyCalls).toBe(3);
  expect(servedModel(response)).toBe(RICH);
});

test("lease is not applied without a cacheKey", async () => {
  let policyCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: { mock: textExecutor("hi") },
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }] };

  await router.fetch(jsonRequest("/v1/chat/completions", body));
  await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(policyCalls).toBe(2);
});

test("abandoned leases expire after the TTL", async () => {
  let policyCalls = 0;
  const now = Date.now();
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: { mock: textExecutor("hi") },
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "conv-expiry" };

  // Commit a lease via a real request.
  await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(policyCalls).toBe(1);

  // Simulate time passing beyond the 30-minute TTL.
  const originalNow = Date.now;
  (globalThis as { Date: { now: () => number } }).Date.now = () => now + 31 * 60_000;

  try {
    // The next request with the same cacheKey sees the lease expired and
    // calls the policy again.
    await router.fetch(jsonRequest("/v1/chat/completions", body));
    expect(policyCalls).toBe(2);
  } finally {
    (globalThis as { Date: { now: () => number } }).Date.now = originalNow;
  }
});

test("active lease refreshes its TTL on each served turn", async () => {
  let policyCalls = 0;
  const start = Date.now();
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: { mock: textExecutor("hi") },
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "conv-refresh" };

  // Commit a lease at t=0.
  await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(policyCalls).toBe(1);

  // Advance 20 minutes (within the 30-minute TTL) and serve a turn, which
  // should refresh the lease's expiry to now + 30 minutes.
  const originalNow = Date.now;
  (globalThis as { Date: { now: () => number } }).Date.now = () => start + 20 * 60_000;
  try {
    await router.fetch(jsonRequest("/v1/chat/completions", body));
    expect(policyCalls).toBe(1);
  } finally {
    (globalThis as { Date: { now: () => number } }).Date.now = originalNow;
  }

  // Advance to 45 minutes from start. The lease was refreshed at 20m to
  // expire at 50m, so it must still hold (no policy call). Without the
  // refresh, a 30-minute TTL from t=0 would have expired at t=45m.
  (globalThis as { Date: { now: () => number } }).Date.now = () => start + 45 * 60_000;
  try {
    await router.fetch(jsonRequest("/v1/chat/completions", body));
    expect(policyCalls).toBe(1);
  } finally {
    (globalThis as { Date: { now: () => number } }).Date.now = originalNow;
  }
});

test("custom LeaseStore is used instead of the in-memory default", async () => {
  let policyCalls = 0;
  const leases = new Map<string, RouterLease>();
  const store: LeaseStore = {
    get: (key) => leases.get(key),
    set: (key, lease) => {
      leases.set(key, lease);
    },
    delete: (key) => {
      leases.delete(key);
    },
    pruneExpired: (nowMs) => {
      for (const [key, lease] of leases) {
        if (lease.expiresAt <= nowMs) leases.delete(key);
      }
    },
  };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 3 };
    },
    executors: { mock: textExecutor("hi") },
    leaseStore: store,
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "custom-store" };
  await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(policyCalls).toBe(1);
  expect(leases.get("custom-store")?.turnsRemaining).toBe(3);

  // Second call should be served from the custom store without calling the policy.
  await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(policyCalls).toBe(1);
  expect(leases.get("custom-store")?.turnsRemaining).toBe(2);
});

test("async LeaseStore methods are awaited and expired leases are never honored", async () => {
  let policyCalls = 0;
  const leases = new Map<string, RouterLease>();
  const store: LeaseStore = {
    get: async (key) => leases.get(key),
    set: async (key, lease) => {
      leases.set(key, lease);
    },
    delete: async (key) => {
      leases.delete(key);
    },
    // Deliberately lazy: the router's defensive expiry check must cover it.
    pruneExpired: async () => {},
  };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 3 };
    },
    executors: { mock: textExecutor("hi") },
    leaseStore: store,
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "async-store" };
  const first = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(first.status).toBe(200);
  expect(policyCalls).toBe(1);
  expect(leases.get("async-store")?.turnsRemaining).toBe(3);

  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(1);
  expect(leases.get("async-store")?.turnsRemaining).toBe(2);

  // An expired lease must fall through to fresh selection even though
  // pruneExpired left it in place.
  leases.set("async-store", {
    model: RICH,
    reasoningEffort: "high",
    turnsRemaining: 5,
    expiresAt: Date.now() - 1,
  });
  const third = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(third.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("invalid leaseTurnsRemaining values are policy errors", async () => {
  for (const leaseTurnsRemaining of [-1, 1.5, Number.NaN]) {
    const router = createRouter({
      models: [RICH_MODEL],
      policy: () => ({ model: RICH, reasoningEffort: "high", leaseTurnsRemaining }),
      executors: { mock: { execute: () => { throw new Error("must not execute"); } } },
    });
    const response = await router.fetch(jsonRequest("/v1/chat/completions", {
      model: "my-router",
      messages: [{ role: "user", content: "hello" }],
    }));
    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({
      error: { code: "policy_invalid_lease_turns" },
    });
  }
});

test("hooks fire on selection, completion, and error", async () => {
  const selections: string[] = [];
  const completions: string[] = [];
  const errors: string[] = [];
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: { mock: textExecutor("result") },
    hooks: {
      onSelection: (selection) => selections.push(selection.decision.selectedModel),
      onCompletion: (completion) => completions.push(completion.content[0]?.type === "text" ? completion.content[0].text : ""),
      onError: (error) => errors.push(error.code),
    },
  });

  await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(selections).toEqual([RICH]);
  expect(completions).toEqual(["result"]);
  expect(errors).toEqual([]);
});

test("fallback retries on a different model when the primary executor fails", async () => {
  let primaryCalls = 0;
  let fallbackCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: {
      mock: {
        execute: () => {
          primaryCalls += 1;
          throw new Error("primary executor failed");
        },
      },
      "fallback-mock": {
        execute: () => {
          fallbackCalls += 1;
          return { type: "complete", output: { content: [{ type: "text", text: "fallback result" }], finishReason: "stop" } };
        },
      },
    },
    fallback: { enabled: true, requiresDifferentProvider: false },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(response.status).toBe(200);
  expect(primaryCalls).toBe(1);
  expect(fallbackCalls).toBe(1);
  const body = await response.json();
  expect(body.model).toBe("fallback/model");
  expect(body.dari_routing.selected_model).toBe("fallback/model");
});

test("fallback reports an honest selection to payloads and hooks", async () => {
  const selectionDecisions: unknown[] = [];
  const completionDecisions: unknown[] = [];
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_MODEL],
    policy: () => ({
      model: RICH,
      reasoningEffort: "high",
      reason: "primary is best",
      leaseTurnsRemaining: 2,
    }),
    executors: {
      mock: { execute: () => { throw new Error("primary down"); } },
      "fallback-mock": {
        execute: () => ({
          type: "complete",
          output: { content: [{ type: "text", text: "fallback result" }], finishReason: "stop" },
        }),
      },
    },
    fallback: { enabled: true },
    hooks: {
      onSelection: (selection) => selectionDecisions.push(selection.decision),
      onCompletion: (_completion, selection) => completionDecisions.push(selection.decision),
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "honest-fallback",
  }));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.dari_routing).toEqual({
    requested_model: "my-router",
    selected_model: "fallback/model",
    reasoning_effort: "high",
    reason: "Fell back to 'fallback/model' after executor for 'rich/model' failed. Original reason: primary is best",
  });
  // onSelection observes the pre-execution primary decision, lease included.
  expect(selectionDecisions).toEqual([{
    selectedModel: RICH,
    reasoningEffort: "high",
    reason: "primary is best",
    leaseTurnsRemaining: 2,
  }]);
  // onCompletion observes what was actually served: the fallback model with a
  // fallback reason and no leaseTurnsRemaining — that lease was released.
  expect(completionDecisions).toEqual([{
    selectedModel: "fallback/model",
    reasoningEffort: "high",
    reason: "Fell back to 'fallback/model' after executor for 'rich/model' failed. Original reason: primary is best",
  }]);
});

test("throwing hooks never affect non-streaming responses", async () => {
  const failingHooks = {
    onSelection: () => { throw new Error("onSelection exploded"); },
    onCompletion: () => { throw new Error("onCompletion exploded"); },
    onError: () => { throw new Error("onError exploded"); },
  };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: { mock: textExecutor("still served") },
    hooks: failingHooks,
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));
  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({
    choices: [{ message: { content: "still served" } }],
  });

  const failingRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: { mock: { execute: () => { throw new Error("upstream unavailable"); } } },
    hooks: failingHooks,
  });
  const errorResponse = await failingRouter.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));
  expect(errorResponse.status).toBe(502);
  expect(await errorResponse.json()).toMatchObject({
    error: { code: "executor_setup_failed", message: "upstream unavailable" },
  });
});

test("throwing onStreamClose still terminates the stream normally", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "hello" },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
    hooks: {
      onStreamClose: () => { throw new Error("onStreamClose exploded"); },
    },
  });

  const openAIResponse = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const openAIBody = await openAIResponse.text();
  expect(openAIResponse.status).toBe(200);
  expect(openAIBody.endsWith("data: [DONE]\n\n")).toBe(true);

  const anthropicResponse = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const anthropicBody = await anthropicResponse.text();
  expect(anthropicBody.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);
});

function signatureDeltas(body: string): string[] {
  return [...body.matchAll(/"signature_delta","signature":"([^"]*)"/g)].map((match) => match[1]!);
}

test("streamed thinking without a continuation gets a portable signature that replays", async () => {
  const source = { provider: "acme", api: "acme-api", model: "rich/model" };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "reasoning_delta", index: 0, delta: "Let me think." },
            { type: "reasoning_end", index: 0, source },
            { type: "text_delta", index: 1, delta: "Answer." },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "think" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  const [signature] = signatureDeltas(body);
  expect(signature).toStartWith("dari-ir-v1.");
  expect(body.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);

  const replayed = anthropicRequest({
    model: "my-router",
    max_tokens: 64,
    messages: [
      { role: "user", content: "think" },
      {
        role: "assistant",
        content: [
          { type: "thinking", thinking: "Let me think.", signature },
          { type: "text", text: "Answer." },
        ],
      },
      { role: "user", content: "next" },
    ],
  });
  const reasoning = replayed.items.find((item) => item.type === "reasoning");
  expect(reasoning).toMatchObject({ type: "reasoning", source });
});

test("streamed thinking with a continuation gets a provider-continuation signature", async () => {
  const continuation = {
    kind: "anthropic_thinking" as const,
    source: { provider: "anthropic", api: "anthropic-messages", model: "claude-test" },
    thinking: "Let me think.",
    signature: "native-sig",
  };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "reasoning_delta", index: 0, delta: "Let me think." },
            { type: "reasoning_end", index: 0, continuation, source: continuation.source },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "think" }],
    stream: true,
  }));
  const body = await response.text();
  const [signature] = signatureDeltas(body);
  expect(signature).toStartWith("dari-pcs-v1.");
});

test("streamed redacted thinking is a complete block carrying its data", async () => {
  const source = { provider: "anthropic", api: "anthropic-messages", model: "claude-test" };
  const continuation = {
    kind: "anthropic_redacted_thinking" as const,
    source,
    data: "native-redacted-blob",
  };
  for (const endEvent of [
    { type: "reasoning_end", index: 0, redacted: true, continuation, source } as const,
    { type: "reasoning_end", index: 0, redacted: true, source } as const,
  ]) {
    const router = createRouter({
      models: [RICH_MODEL],
      policy: () => ({ model: RICH }),
      executors: {
        mock: {
          execute: () => ({
            type: "stream",
            events: asyncEvents([
              endEvent,
              { type: "text_delta", index: 1, delta: "Answer." },
              { type: "finish", finishReason: "stop" },
            ]),
          }),
        },
      },
    });

    const response = await router.fetch(jsonRequest("/v1/messages", {
      model: "my-router",
      max_tokens: 64,
      messages: [{ role: "user", content: "think" }],
      stream: true,
    }));
    const body = await response.text();

    expect(response.status).toBe(200);
    expect(signatureDeltas(body)).toEqual([]);
    const match = /"content_block":\{"type":"redacted_thinking","data":"([^"]+)"\}/.exec(body);
    expect(match).not.toBeNull();
    const data = match![1]!;
    expect(data).toStartWith(endEvent.continuation ? "dari-pcs-v1." : "dari-ir-v1.");
    const blockStart = body.indexOf('"type":"redacted_thinking"');
    const blockStop = body.indexOf('"type":"content_block_stop","index":0');
    expect(blockStop).toBeGreaterThan(blockStart);
    expect(body.endsWith('event: message_stop\ndata: {"type":"message_stop"}\n\n')).toBe(true);

    const replayed = anthropicRequest({
      model: "my-router",
      max_tokens: 64,
      messages: [
        { role: "user", content: "think" },
        {
          role: "assistant",
          content: [
            { type: "redacted_thinking", data },
            { type: "text", text: "Answer." },
          ],
        },
        { role: "user", content: "next" },
      ],
    });
    const reasoning = replayed.items.find((item) => item.type === "reasoning");
    expect(reasoning).toMatchObject({ type: "reasoning", source });
  }
});

test("slow readers exert backpressure instead of draining the executor", async () => {
  let nextCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            [Symbol.asyncIterator]() {
              let index = 0;
              return {
                async next() {
                  nextCalls += 1;
                  if (index < 100) {
                    return {
                      done: false as const,
                      value: { type: "text_delta" as const, index: 0, delta: `chunk-${index++}` },
                    };
                  }
                  return {
                    done: false as const,
                    value: { type: "finish" as const, finishReason: "stop" as const },
                  };
                },
                async return() {
                  return { done: true as const, value: undefined };
                },
              };
            },
          },
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const reader = response.body!.getReader();
  await reader.read();
  await reader.read();
  await reader.read();

  expect(nextCalls).toBeLessThan(10);
  await reader.cancel("done reading");
});

test("stream contract errors abort the executor signal and suppress the terminator", async () => {
  let executorSignal: AbortSignal | undefined;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: (input) => {
          executorSignal = input.signal;
          return {
            type: "stream",
            events: asyncEvents([
              { type: "text_delta", index: 0, delta: "hello" },
              { type: "finish", finishReason: "stop" },
              { type: "text_delta", index: 0, delta: "after finish" },
            ]),
          };
        },
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(body).toContain('"code":"stream_invalid"');
  expect(body).not.toContain("data: [DONE]");
  expect(executorSignal?.aborted).toBe(true);
});

test("mid-stream executor failure after output emits an in-stream error without a terminator", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            async *[Symbol.asyncIterator]() {
              yield { type: "text_delta", index: 0, delta: "partial" } as const;
              throw new Error("provider connection lost");
            },
          },
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"content":"partial"');
  expect(body).toContain('"message":"provider connection lost"');
  expect(body).not.toContain("data: [DONE]");
});

test("OpenAI streamed usage arrives in a separate final chunk with empty choices", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "hello" },
            {
              type: "finish",
              finishReason: "stop",
              usage: { inputTokens: 3, outputTokens: 1 },
            },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();
  const chunks = body
    .split("\n\n")
    .filter((line) => line.startsWith("data: ") && !line.includes("[DONE]"))
    .map((line) => JSON.parse(line.slice("data: ".length)));

  const finishChunk = chunks.find((chunk) => chunk.choices?.[0]?.finish_reason === "stop");
  expect(finishChunk).toBeDefined();
  expect(finishChunk.usage).toBeUndefined();
  const usageChunk = chunks.at(-1);
  expect(usageChunk).toMatchObject({
    choices: [],
    usage: { prompt_tokens: 3, completion_tokens: 1, total_tokens: 4 },
  });
  expect(body.endsWith("data: [DONE]\n\n")).toBe(true);
});

test("fallback success dissolves the lease pinning the failing primary", async () => {
  let policyCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: { execute: () => { throw new Error("primary down"); } },
      "fallback-mock": {
        execute: () => ({ type: "complete", output: { content: [{ type: "text", text: "fallback" }], finishReason: "stop" } }),
      },
    },
    fallback: { enabled: true },
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "lease-fallback" };
  const first = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(first.status).toBe(200);
  expect(servedModel(first)).toBe("fallback/model");
  expect(policyCalls).toBe(1);

  // The lease pinned the failing primary; fallback success removed it, so
  // the next turn selects fresh instead of failing into fallback again.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("failed serves with fallback disabled drop the lease", async () => {
  let policyCalls = 0;
  let executorCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => {
          executorCalls += 1;
          if (executorCalls === 1) throw new Error("primary down");
          return {
            type: "complete",
            output: { content: [{ type: "text", text: "recovered" }], finishReason: "stop" },
          };
        },
      },
    },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-failed-serve",
  };
  const first = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(first.status).toBe(502);
  expect(await first.json()).toMatchObject({
    error: { code: "executor_setup_failed", message: "primary down" },
  });
  expect(policyCalls).toBe(1);

  // The failed serve dropped the lease, so the next turn with the same
  // cacheKey re-consults the policy instead of short-circuiting back to the
  // model that just failed.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("cancellation during stream priming keeps the lease", async () => {
  let policyCalls = 0;
  let executorCalls = 0;
  const requestController = new AbortController();
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => {
          executorCalls += 1;
          if (executorCalls === 1) {
            return {
              type: "stream",
              events: {
                [Symbol.asyncIterator]() {
                  return {
                    async next(): Promise<IteratorResult<RouterStreamEvent>> {
                      requestController.abort("client disconnected");
                      throw new Error("socket closed");
                    },
                  };
                },
              },
            };
          }
          return {
            type: "complete",
            output: { content: [{ type: "text", text: "hi again" }], finishReason: "stop" },
          };
        },
      },
    },
  });

  const streamBody = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-cancelled-prime",
    stream: true,
  };
  const first = await router.fetch(
    jsonRequest("/v1/chat/completions", streamBody, requestController.signal),
  );
  expect(first.status).toBe(499);
  expect(await first.json()).toMatchObject({ error: { code: "request_cancelled" } });
  expect(policyCalls).toBe(1);

  // The user aborted; the model did not fail, so the lease survives and the
  // next turn short-circuits to it without re-consulting the policy.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", {
    ...streamBody,
    stream: false,
  }));
  expect(second.status).toBe(200);
  expect(servedModel(second)).toBe(RICH);
  expect(policyCalls).toBe(1);
});

test("mid-stream failure of a leased model drops the lease", async () => {
  let policyCalls = 0;
  let executorCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => {
          executorCalls += 1;
          if (executorCalls === 1) {
            return {
              type: "stream",
              events: {
                async *[Symbol.asyncIterator]() {
                  yield { type: "text_delta", index: 0, delta: "partial" } as const;
                  throw new Error("provider connection lost");
                },
              },
            };
          }
          return {
            type: "complete",
            output: { content: [{ type: "text", text: "recovered" }], finishReason: "stop" },
          };
        },
      },
    },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-mid-stream-failure",
  };
  const first = await router.fetch(
    jsonRequest("/v1/chat/completions", { ...body, stream: true }),
  );
  const firstBody = await first.text();
  expect(first.status).toBe(200);
  expect(firstBody).toContain('"content":"partial"');
  expect(firstBody).toContain('"message":"provider connection lost"');
  expect(firstBody).not.toContain("data: [DONE]");
  expect(policyCalls).toBe(1);

  // The model failed mid-response, so the lease is gone: the next turn with
  // the same cacheKey re-consults the policy instead of short-circuiting
  // back to the model that just failed.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("reader cancellation mid-stream keeps the lease", async () => {
  let policyCalls = 0;
  let executorCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => {
          executorCalls += 1;
          if (executorCalls === 1) {
            return {
              type: "stream",
              events: {
                async *[Symbol.asyncIterator]() {
                  yield { type: "text_delta", index: 0, delta: "hello" } as const;
                  yield { type: "text_delta", index: 0, delta: " world" } as const;
                  yield { type: "finish", finishReason: "stop" } as const;
                },
              },
            };
          }
          return {
            type: "complete",
            output: { content: [{ type: "text", text: "hi again" }], finishReason: "stop" },
          };
        },
      },
    },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-reader-cancel",
  };
  const first = await router.fetch(
    jsonRequest("/v1/chat/completions", { ...body, stream: true }),
  );
  const reader = first.body!.getReader();
  await reader.read();
  await reader.cancel("client went away");
  expect(policyCalls).toBe(1);

  // The reader walked away; the model did not fail, so the lease survives
  // and the next turn short-circuits to it without re-consulting the policy.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(servedModel(second)).toBe(RICH);
  expect(policyCalls).toBe(1);
});

test("leases dissolve when the leased model is no longer a candidate", async () => {
  let policyCalls = 0;
  const router = createRouter({
    models: [BASIC_MODEL, RICH_MODEL],
    policy: ({ candidates }) => {
      policyCalls += 1;
      return {
        model: candidates.some((candidate) => candidate.id === BASIC) ? BASIC : RICH,
        leaseTurnsRemaining: 5,
      };
    },
    executors: { mock: textExecutor("hi") },
  });

  const textBody = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "conv-image" };
  const first = await router.fetch(jsonRequest("/v1/chat/completions", textBody));
  expect(servedModel(first)).toBe(BASIC);
  expect(policyCalls).toBe(1);

  // The next turn adds an image, which BASIC cannot serve: the lease must
  // dissolve and the policy must run against the new candidate set.
  const imageBody = {
    model: "my-router",
    messages: [{
      role: "user",
      content: [{ type: "image_url", image_url: { url: "https://example.com/image.png" } }],
    }],
    prompt_cache_key: "conv-image",
  };
  const second = await router.fetch(jsonRequest("/v1/chat/completions", imageBody));
  expect(servedModel(second)).toBe(RICH);
  expect(policyCalls).toBe(2);
});

test("fallback serves streamed responses and reports its own model and effort", async () => {
  let fallbackEffort: string | undefined;
  const streamCloseDecisions: unknown[] = [];
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_LOW_MODEL],
    policy: () => ({
      model: RICH,
      reasoningEffort: "high",
      reason: "primary is best",
      leaseTurnsRemaining: 2,
    }),
    executors: {
      mock: { execute: () => { throw new Error("primary down"); } },
      "fallback-mock": {
        execute: (input) => {
          fallbackEffort = input.decision.reasoningEffort;
          return {
            type: "stream",
            events: asyncEvents([
              { type: "text_delta", index: 0, delta: "fallback stream" },
              { type: "finish", finishReason: "stop" },
            ]),
          };
        },
      },
    },
    fallback: { enabled: true },
    hooks: {
      onStreamClose: (_completion, selection) => streamCloseDecisions.push(selection.decision),
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "honest-fallback-stream",
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  // The fallback model does not support the decision's "high" effort, so it
  // runs at its own default.
  expect(fallbackEffort).toBe("low");
  expect(response.headers.get("X-Router-Selected-Model")).toBe("fallback/model");
  expect(response.headers.get("X-Router-Reasoning-Effort")).toBe("low");
  expect(body).toContain('"content":"fallback stream"');
  expect(body).toContain('"selected_model":"fallback/model"');
  // The streamed dari_routing describes the fallback, not the failed
  // primary decision.
  expect(body).toContain(
    JSON.stringify("Fell back to 'fallback/model' after executor for 'rich/model' failed. Original reason: primary is best"),
  );
  expect(body.endsWith("data: [DONE]\n\n")).toBe(true);
  // onStreamClose observes the served selection with no leaseTurnsRemaining —
  // the primary's lease was released when its executor failed.
  expect(streamCloseDecisions).toEqual([{
    selectedModel: "fallback/model",
    reasoningEffort: "low",
    reason: "Fell back to 'fallback/model' after executor for 'rich/model' failed. Original reason: primary is best",
  }]);
});

test("streaming fallback retries when the primary stream fails priming", async () => {
  let policyCalls = 0;
  let primaryIteratorClosed = false;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_LOW_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            [Symbol.asyncIterator]() {
              return {
                async next(): Promise<IteratorResult<RouterStreamEvent>> {
                  throw new Error("provider connection failed");
                },
                async return(): Promise<IteratorResult<RouterStreamEvent>> {
                  primaryIteratorClosed = true;
                  return { done: true, value: undefined };
                },
              };
            },
          },
        }),
      },
      "fallback-mock": {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "fallback stream" },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
    fallback: { enabled: true },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-prime-fallback",
    stream: true,
  };
  const response = await router.fetch(jsonRequest("/v1/chat/completions", body));
  const text = await response.text();

  expect(response.status).toBe(200);
  expect(primaryIteratorClosed).toBe(true);
  expect(response.headers.get("X-Router-Selected-Model")).toBe("fallback/model");
  expect(response.headers.get("X-Router-Reasoning-Effort")).toBe("low");
  expect(text).toContain('"content":"fallback stream"');
  expect(text).toContain('"selected_model":"fallback/model"');
  expect(text.endsWith("data: [DONE]\n\n")).toBe(true);

  // The lease pinned the failing primary; the prime-failure fallback dropped
  // it, so the next turn selects fresh instead of skipping the policy.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("cancellation during stream priming maps to request_cancelled without fallback", async () => {
  const requestController = new AbortController();
  let fallbackCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_LOW_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            [Symbol.asyncIterator]() {
              return {
                async next(): Promise<IteratorResult<RouterStreamEvent>> {
                  requestController.abort("client disconnected");
                  throw new Error("socket closed");
                },
              };
            },
          },
        }),
      },
      "fallback-mock": {
        execute: () => {
          fallbackCalls += 1;
          throw new Error("fallback must not run");
        },
      },
    },
    fallback: { enabled: true },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }, requestController.signal));

  expect(response.status).toBe(499);
  expect(await response.json()).toMatchObject({ error: { code: "request_cancelled" } });
  expect(fallbackCalls).toBe(0);
});

test("prime failures without fallback surface the provider error unchanged", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            async *[Symbol.asyncIterator]() {
              throw new Error("provider connection failed");
            },
          },
        }),
      },
    },
    fallback: { enabled: false },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));

  expect(response.status).toBe(502);
  expect(await response.json()).toMatchObject({
    error: { code: "stream_setup_failed", message: "provider connection failed" },
  });
});

test("mode-mismatched leased primary retries the fallback and reports its model", async () => {
  let policyCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_LOW_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        // Contract violation: a complete result for a streaming request.
        execute: () => ({
          type: "complete",
          output: { content: [{ type: "text", text: "wrong mode" }], finishReason: "stop" },
        }),
      },
      "fallback-mock": {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "text_delta", index: 0, delta: "fallback stream" },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
    fallback: { enabled: true },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-mode-mismatch-fallback",
    stream: true,
  };
  const response = await router.fetch(jsonRequest("/v1/chat/completions", body));
  const text = await response.text();

  expect(response.status).toBe(200);
  expect(response.headers.get("X-Router-Selected-Model")).toBe("fallback/model");
  expect(text).toContain('"content":"fallback stream"');
  expect(text).toContain('"selected_model":"fallback/model"');
  expect(text.endsWith("data: [DONE]\n\n")).toBe(true);

  // The contract-violating primary lost its lease, so the next same-cacheKey
  // turn re-consults the policy instead of short-circuiting to it.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("mode-mismatched leased primary without fallback surfaces the error and drops the lease", async () => {
  let policyCalls = 0;
  let executorCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => {
          executorCalls += 1;
          if (executorCalls === 1) {
            // Contract violation: a complete result for a streaming request.
            return {
              type: "complete",
              output: { content: [{ type: "text", text: "wrong mode" }], finishReason: "stop" },
            };
          }
          return {
            type: "stream",
            events: asyncEvents([
              { type: "text_delta", index: 0, delta: "recovered" },
              { type: "finish", finishReason: "stop" },
            ]),
          };
        },
      },
    },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-mode-mismatch",
    stream: true,
  };
  const first = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(first.status).toBe(502);
  expect(await first.json()).toMatchObject({ error: { code: "executor_mode_mismatch" } });
  expect(policyCalls).toBe(1);

  // The lease died with the contract failure: the next same-cacheKey turn
  // re-consults the policy instead of short-circuiting to the broken primary.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);
});

test("aborts during the fallback attempt still drop the failed primary's lease", async () => {
  const requestController = new AbortController();
  let policyCalls = 0;
  let primaryCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_LOW_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => {
          primaryCalls += 1;
          if (primaryCalls === 1) throw new Error("primary down");
          return {
            type: "complete",
            output: { content: [{ type: "text", text: "recovered" }], finishReason: "stop" },
          };
        },
      },
      "fallback-mock": {
        // Hangs until the abort arrives mid-fallback, then fails with it.
        execute: (input) =>
          new Promise((_, reject) => {
            input.signal.addEventListener(
              "abort",
              () => reject(new Error("fallback aborted")),
              { once: true },
            );
            requestController.abort("client disconnected");
          }),
      },
    },
    fallback: { enabled: true },
  });

  const body = {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "lease-abort-mid-fallback",
  };
  const first = await router.fetch(
    jsonRequest("/v1/chat/completions", body, requestController.signal),
  );
  expect(first.status).toBe(499);
  expect(await first.json()).toMatchObject({ error: { code: "request_cancelled" } });
  expect(policyCalls).toBe(1);

  // The primary's non-cancelled failure dropped the lease before the
  // fallback attempt, so the abort mid-fallback cannot resurrect it: the
  // next same-cacheKey turn re-consults the policy.
  const second = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(servedModel(second)).toBe(RICH);
  expect(policyCalls).toBe(2);
});

test("hosted tool call history filters models without tool use", async () => {
  let candidateIds: string[] = [];
  const router = createRouter({
    models: [BASIC_MODEL, RICH_MODEL],
    policy: ({ candidates }) => {
      candidateIds = candidates.map((candidate) => candidate.id);
      return { model: candidates[0]!.id };
    },
    executors: {
      mock: {
        execute: () => ({
          type: "complete",
          output: { content: [{ type: "text", text: "ok" }], finishReason: "stop" },
        }),
      },
    },
  });

  // Follow-up turn replaying hosted web-search history without a tools array.
  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [
      { role: "user", content: "search please" },
      {
        role: "assistant",
        content: null,
        reasoning_details: [{
          type: "reasoning.encrypted",
          id: "rs_1",
          data: encodeProviderContinuationState({
            kind: "openai_reasoning",
            source: { provider: "openai", api: "openai-responses", model: "gpt-5.4" },
            encryptedContent: "enc",
            providerItemId: "rs_1",
            hostedToolCallIds: ["ws_1"],
          }),
        }],
        tool_calls: [{
          id: "ws_1",
          type: "function",
          function: {
            name: "web_search",
            arguments: JSON.stringify({ type: "web_search_call", id: "ws_1", status: "completed", query: "test" }),
          },
        }],
      },
      { role: "user", content: "and then?" },
    ],
  }));

  expect(response.status).toBe(200);
  expect(candidateIds).toEqual([RICH]);
});

test("empty cache keys never share a lease bucket", async () => {
  expect(openAIChatRequest({
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "",
  }).cacheKey).toBeUndefined();
  expect(anthropicRequest({
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    prompt_cache_key: "  ",
  }).cacheKey).toBeUndefined();

  let policyCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      policyCalls += 1;
      return { model: RICH, leaseTurnsRemaining: 5 };
    },
    executors: {
      mock: {
        execute: () => ({
          type: "complete",
          output: { content: [{ type: "text", text: "hi" }], finishReason: "stop" },
        }),
      },
    },
  });

  const emptyKeyBody = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "" };
  await router.fetch(jsonRequest("/v1/chat/completions", emptyKeyBody));
  await router.fetch(jsonRequest("/v1/chat/completions", emptyKeyBody));
  expect(policyCalls).toBe(2);

  const keyedBody = { ...emptyKeyBody, prompt_cache_key: "conv-real" };
  await router.fetch(jsonRequest("/v1/chat/completions", keyedBody));
  await router.fetch(jsonRequest("/v1/chat/completions", keyedBody));
  expect(policyCalls).toBe(3);
});

test("Anthropic text interleaving with an open thinking block is a stream contract error", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "reasoning_delta", index: 0, delta: "thinking..." },
            { type: "text_delta", index: 1, delta: "text while thinking" },
            { type: "reasoning_end", index: 0 },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain("event: error");
  expect(body).toContain("cannot interleave with an open thinking block");
  expect(body).not.toContain("event: message_stop");
});

test("OpenAI streamed reasoning without a continuation emits a portable detail that replays", async () => {
  const source = { provider: "acme", api: "acme-api", model: "rich/model" };
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: asyncEvents([
            { type: "reasoning_delta", index: 0, delta: "Let me think." },
            { type: "reasoning_end", index: 0, source },
            { type: "text_delta", index: 1, delta: "Answer." },
            { type: "finish", finishReason: "stop" },
          ]),
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "think" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  const detailChunk = body
    .split("\n\n")
    .filter((line) => line.startsWith("data: ") && !line.includes("[DONE]"))
    .map((line) => JSON.parse(line.slice("data: ".length)))
    .find((chunk) => chunk.choices?.[0]?.delta?.reasoning_details !== undefined);
  expect(detailChunk).toBeDefined();
  const detail = detailChunk.choices[0].delta.reasoning_details[0];
  expect(String(detail.data)).toStartWith("dari-ir-v1.");

  const replayed = openAIChatRequest({
    model: "my-router",
    messages: [
      { role: "user", content: "think" },
      {
        role: "assistant",
        content: "Answer.",
        reasoning_content: "Let me think.",
        reasoning_details: [detail],
      },
      { role: "user", content: "next" },
    ],
  });
  const reasoning = replayed.items.find((item) => item.type === "reasoning");
  expect(reasoning).toMatchObject({ type: "reasoning", source });
});

test("fallback with requiresDifferentProvider skips same-provider candidates", async () => {
  const executed: string[] = [];
  const succeedingExecutor = (label: string): RouterExecutor => ({
    execute: () => {
      executed.push(label);
      return {
        type: "complete",
        output: { content: [{ type: "text", text: label }], finishReason: "stop" },
      };
    },
  });
  const router = createRouter({
    models: [
      { id: "acme/primary", executor: "primary-mock", reasoningEfforts: ["high"] },
      // Same provider as the primary and earlier in candidate order: it must
      // be skipped when requiresDifferentProvider is set.
      { id: "acme/backup", executor: "same-provider-mock", reasoningEfforts: ["high"] },
      { id: "other/backup", executor: "other-provider-mock", reasoningEfforts: ["high"] },
    ],
    policy: () => ({ model: "acme/primary", reasoningEffort: "high" }),
    executors: {
      "primary-mock": {
        execute: () => {
          executed.push("primary");
          throw new Error("primary down");
        },
      },
      "same-provider-mock": succeedingExecutor("same-provider"),
      "other-provider-mock": succeedingExecutor("other-provider"),
    },
    fallback: { enabled: true, requiresDifferentProvider: true },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(response.status).toBe(200);
  expect(executed).toEqual(["primary", "other-provider"]);
  const body = await response.json();
  expect(body.dari_routing.selected_model).toBe("other/backup");
  expect(servedModel(response)).toBe("other/backup");
});

test("mid-stream failure with fallback enabled emits an error frame without retrying", async () => {
  let fallbackCalls = 0;
  const router = createRouter({
    models: [RICH_MODEL, FALLBACK_LOW_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: {
      mock: {
        execute: () => ({
          type: "stream",
          events: {
            async *[Symbol.asyncIterator]() {
              yield { type: "text_delta", index: 0, delta: "partial" } as const;
              throw new Error("provider connection lost");
            },
          },
        }),
      },
      "fallback-mock": {
        execute: () => {
          fallbackCalls += 1;
          throw new Error("fallback must not run after bytes were sent");
        },
      },
    },
    fallback: { enabled: true },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
    stream: true,
  }));
  const body = await response.text();

  expect(response.status).toBe(200);
  expect(body).toContain('"content":"partial"');
  expect(body).toContain('"message":"provider connection lost"');
  expect(body).not.toContain("data: [DONE]");
  // Bytes already reached the client, so fallback must not re-execute.
  expect(fallbackCalls).toBe(0);
});

test("onError receives the normalized error and the served selection", async () => {
  const observed: Array<{ code: string; message: string; model: string }> = [];
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: { mock: { execute: () => { throw new Error("upstream unavailable"); } } },
    hooks: {
      onError: (error, selection) => observed.push({
        code: error.code,
        message: error.message,
        model: selection.decision.selectedModel,
      }),
    },
  });

  const response = await router.fetch(jsonRequest("/v1/chat/completions", {
    model: "my-router",
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(response.status).toBe(502);
  expect(observed).toEqual([{
    code: "executor_setup_failed",
    message: "upstream unavailable",
    model: RICH,
  }]);
});

test("Anthropic completions carry cache usage on the wire fields", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH, reasoningEffort: "high" }),
    executors: {
      mock: {
        execute: () => ({
          type: "complete",
          output: {
            content: [{ type: "text", text: "cached answer" }],
            finishReason: "stop",
            usage: {
              inputTokens: 10,
              outputTokens: 4,
              cacheReadTokens: 90,
              cacheWriteTokens: 6,
            },
          },
        }),
      },
    },
  });

  const response = await router.fetch(jsonRequest("/v1/messages", {
    model: "my-router",
    max_tokens: 64,
    messages: [{ role: "user", content: "hello" }],
  }));

  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.usage).toEqual({
    input_tokens: 10,
    output_tokens: 4,
    cache_read_input_tokens: 90,
    cache_creation_input_tokens: 6,
  });
});

// Lease-store failures are advisory: leases are an optimization, so a flaky
// injected store (Redis blip, DB timeout) must never fail routing. A failed
// read degrades to policy-only selection; a failed write serves the selection
// without persisting the lease.
test("a rejecting LeaseStore degrades to policy-only selection", async () => {
  let getPolicyCalls = 0;
  const rejectingGet: LeaseStore = {
    get: () => Promise.reject(new Error("store get down")),
    set: () => {},
    delete: () => {},
    pruneExpired: () => Promise.reject(new Error("store prune down")),
  };
  const getRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      getPolicyCalls += 1;
      return { model: RICH, reasoningEffort: "high" };
    },
    executors: { mock: textExecutor("hi") },
    leaseStore: rejectingGet,
  });
  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "reject-store" };
  const getResponse = await getRouter.fetch(jsonRequest("/v1/chat/completions", body));
  expect(getResponse.status).toBe(200);
  expect(getPolicyCalls).toBe(1);
  const getBody = await getResponse.json();
  expect(getBody.choices[0].message.content).toBe("hi");

  let setPolicyCalls = 0;
  const rejectingSet: LeaseStore = {
    get: () => undefined,
    set: () => Promise.reject(new Error("store set down")),
    delete: () => {},
    pruneExpired: () => {},
  };
  const setRouter = createRouter({
    models: [RICH_MODEL],
    policy: () => {
      setPolicyCalls += 1;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 3 };
    },
    executors: { mock: textExecutor("hi") },
    leaseStore: rejectingSet,
  });
  const first = await setRouter.fetch(jsonRequest("/v1/chat/completions", body));
  expect(first.status).toBe(200);
  // No lease was persisted, so the next same-cacheKey request runs the
  // policy again instead of serving a committed lease.
  const second = await setRouter.fetch(jsonRequest("/v1/chat/completions", body));
  expect(second.status).toBe(200);
  expect(setPolicyCalls).toBe(2);
});

test("concurrent same-cacheKey selections both succeed and leave one consistent lease", async () => {
  let policyCalls = 0;
  let release: (() => void) | undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const router = createRouter({
    models: [RICH_MODEL],
    policy: async () => {
      policyCalls += 1;
      // Hold both selections open until each has passed the lease lookup, so
      // the two set() writes genuinely race on the default in-memory store.
      if (policyCalls === 2) release!();
      await gate;
      return { model: RICH, reasoningEffort: "high", leaseTurnsRemaining: 3 };
    },
    executors: { mock: textExecutor("hi") },
  });

  const body = { model: "my-router", messages: [{ role: "user", content: "hello" }], prompt_cache_key: "race-key" };
  const [first, second] = await Promise.all([
    router.fetch(jsonRequest("/v1/chat/completions", body)),
    router.fetch(jsonRequest("/v1/chat/completions", body)),
  ]);

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  expect(policyCalls).toBe(2);

  // Last write wins: whichever selection committed second left a 3-turn
  // lease, so the next turn short-circuits without another policy call.
  const third = await router.fetch(jsonRequest("/v1/chat/completions", body));
  expect(third.status).toBe(200);
  expect(servedModel(third)).toBe(RICH);
  expect(policyCalls).toBe(2);
});

test("wrong-method requests to known routes return 405 with Allow", async () => {
  const router = createRouter({
    models: [RICH_MODEL],
    policy: () => ({ model: RICH }),
    executors: { mock: { execute: () => { throw new Error("must not execute"); } } },
  });

  for (const path of ["/v1/chat/completions", "/v1/messages"]) {
    const response = await router.fetch(new Request(`https://router.example${path}`, { method: "GET" }));
    expect(response.status).toBe(405);
    expect(response.headers.get("Allow")).toBe("POST");
  }
});

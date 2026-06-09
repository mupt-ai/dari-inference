import { expect, test } from "bun:test";

import { chatCompletionResponse, sseStream } from "./openai";

const routing = { selectedModel: "openai/gpt-4.1-mini", reason: "fast" };

test("maps tool-call messages to OpenAI chat completion shape", () => {
  const response = chatCompletionResponse({
    id: "req_1",
    model: "openai/gpt-4.1-mini",
    routing,
    message: {
      stopReason: "toolUse",
      timestamp: 1_700_000_000_000,
      usage: { input: 10, output: 3, totalTokens: 13 },
      content: [{ type: "toolCall", id: "call_1", name: "get_weather", arguments: { city: "Oakland" } }],
    },
  });

  expect(response).toMatchObject({
    id: "chatcmpl-req_1",
    object: "chat.completion",
    created: 1_700_000_000,
    model: "openai/gpt-4.1-mini",
    choices: [
      {
        index: 0,
        message: {
          role: "assistant",
          content: null,
          tool_calls: [
            {
              id: "call_1",
              type: "function",
              function: { name: "get_weather", arguments: JSON.stringify({ city: "Oakland" }) },
            },
          ],
        },
        finish_reason: "tool_calls",
      },
    ],
    usage: { prompt_tokens: 10, completion_tokens: 3, total_tokens: 13 },
    dari_routing: {
      requested_model: "dari/routing",
      selected_model: "openai/gpt-4.1-mini",
      reason: "fast",
    },
  });
});

test("streams tool-call arguments once when end includes full arguments", async () => {
  async function* events() {
    yield { type: "toolcall_start", index: 0, toolCallId: "call_1", toolName: "get_weather" };
    yield { type: "toolcall_delta", index: 0, delta: '{"city"' };
    yield { type: "toolcall_delta", index: 0, delta: ':"Oakland"}' };
    yield { type: "toolcall_end", index: 0, toolCall: { id: "call_1", name: "get_weather", arguments: { city: "Oakland" } } };
    yield { type: "done", message: { stopReason: "toolUse" } };
  }

  const response = new Response(sseStream({ id: "req_tools", model: "openai/gpt-4.1-mini", routing, events: events() }));
  const argumentChunks = toolCallArgumentChunks(await sseFrames(response));

  expect(argumentChunks.join("")).toBe(JSON.stringify({ city: "Oakland" }));
});

test("does not duplicate tool-call arguments when delta is keyed by id and end is indexed", async () => {
  async function* events() {
    yield { type: "toolcall_delta", toolCallId: "call_1", delta: JSON.stringify({ city: "Oakland" }) };
    yield { type: "toolcall_end", index: 0, toolCall: { id: "call_1", name: "get_weather", arguments: { city: "Oakland" } } };
    yield { type: "done", message: { stopReason: "toolUse" } };
  }

  const response = new Response(sseStream({ id: "req_mixed_tool_key", model: "openai/gpt-4.1-mini", routing, events: events() }));
  const argumentChunks = toolCallArgumentChunks(await sseFrames(response));

  expect(argumentChunks).toEqual([JSON.stringify({ city: "Oakland" })]);
});

test("keeps unindexed tool-call argument tracking isolated by tool call id", async () => {
  async function* events() {
    yield { type: "toolcall_delta", toolCallId: "call_1", delta: JSON.stringify({ city: "Oakland" }) };
    yield { type: "toolcall_end", toolCall: { id: "call_1", name: "get_weather", arguments: { city: "Oakland" } } };
    yield { type: "toolcall_end", toolCall: { id: "call_2", name: "lookup", arguments: { query: "Dari" } } };
    yield { type: "done", message: { stopReason: "toolUse" } };
  }

  const response = new Response(sseStream({ id: "req_multi_tools", model: "openai/gpt-4.1-mini", routing, events: events() }));
  const argumentChunks = toolCallArgumentChunks(await sseFrames(response));

  expect(argumentChunks).toEqual([
    JSON.stringify({ city: "Oakland" }),
    JSON.stringify({ query: "Dari" }),
  ]);
});

test("streams routing metadata, deltas, final stop, and done", async () => {
  async function* events() {
    yield { type: "text_delta", delta: "hello" };
    yield { type: "done", message: { stopReason: "stop", usage: { input: 10, output: 3, cacheRead: 2, cacheWrite: 1, totalTokens: 16 } } };
  }

  const response = new Response(sseStream({ id: "req_2", model: "openai/gpt-4.1-mini", routing, events: events() }));
  const text = await response.text();
  const frames = text.trim().split("\n\n");

  expect(frames[0]).toContain('"dari_routing"');
  expect(frames[2]).toContain('"content":"hello"');
  expect(frames[3]).toContain('"finish_reason":"stop"');
  expect(frames[3]).toContain('"usage":{"prompt_tokens":13,"completion_tokens":3,"total_tokens":16,"prompt_tokens_details":{"cached_tokens":2,"cache_write_tokens":1}}');
  expect(frames.at(-1)).toBe("data: [DONE]");
});

async function sseFrames(response: Response): Promise<Record<string, unknown>[]> {
  const frames: Record<string, unknown>[] = [];
  for (const frame of (await response.text()).trim().split("\n\n")) {
    if (frame === "data: [DONE]") continue;
    const parsed = JSON.parse(frame.replace(/^data: /, ""));
    if (isRecord(parsed)) frames.push(parsed);
  }
  return frames;
}

function toolCallArgumentChunks(frames: Record<string, unknown>[]): string[] {
  const chunks: string[] = [];
  for (const frame of frames) {
    const choices = arrayValue(frame.choices);
    const choice = isRecord(choices[0]) ? choices[0] : {};
    const delta = isRecord(choice.delta) ? choice.delta : {};
    const toolCalls = arrayValue(delta.tool_calls);
    for (const toolCall of toolCalls) {
      if (!isRecord(toolCall) || !isRecord(toolCall.function)) continue;
      const value = toolCall.function.arguments;
      if (typeof value === "string" && value.length > 0) chunks.push(value);
    }
  }
  return chunks;
}

function arrayValue(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

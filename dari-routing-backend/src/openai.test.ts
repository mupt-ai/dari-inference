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

test("streams routing metadata, deltas, final stop, and done", async () => {
  async function* events() {
    yield { type: "text_delta", delta: "hello" };
    yield { type: "done", message: { stopReason: "stop" } };
  }

  const response = new Response(sseStream({ id: "req_2", model: "openai/gpt-4.1-mini", routing, events: events() }));
  const text = await response.text();
  const frames = text.trim().split("\n\n");

  expect(frames[0]).toContain('"dari_routing"');
  expect(frames[2]).toContain('"content":"hello"');
  expect(frames[3]).toContain('"finish_reason":"stop"');
  expect(frames.at(-1)).toBe("data: [DONE]");
});

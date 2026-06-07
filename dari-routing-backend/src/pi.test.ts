import { expect, test } from "bun:test";

import { buildContext } from "./pi_context";

test("maps tool results back to the original function name", () => {
  const context = buildContext({
    model: "dari/routing",
    messages: [
      {
        role: "assistant",
        content: null,
        tool_calls: [
          {
            id: "call_weather",
            type: "function",
            function: { name: "get_weather", arguments: JSON.stringify({ city: "Oakland" }) },
          },
        ],
      },
      { role: "tool", tool_call_id: "call_weather", content: "72 and sunny" },
    ],
  });

  expect(context.messages).toMatchObject([
    {
      role: "assistant",
      content: [{ type: "toolCall", id: "call_weather", name: "get_weather", arguments: { city: "Oakland" } }],
    },
    {
      role: "toolResult",
      toolCallId: "call_weather",
      toolName: "get_weather",
      content: [{ type: "text", text: "72 and sunny" }],
    },
  ]);
});

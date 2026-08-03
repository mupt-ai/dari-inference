import { expect, test } from "bun:test";

import { postAnthropic, postChat } from "./server_test_fixture";

test.each([
  "dari-pcs-v2.x",
  "dari-pcs-v1.not+padded=",
])("chat completions reject malformed continuation state %s with 400, not 500", async (data) => {
  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: "hello" },
      {
        role: "assistant",
        content: "earlier answer",
        reasoning_details: [{ type: "reasoning.encrypted", id: "rd_1", data }],
      },
      { role: "user", content: "continue" },
    ],
  });

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error).toMatchObject({
    type: "invalid_request_error",
    code: "invalid_provider_continuation_state",
    param: "input.reasoning.encrypted_content",
  });
});

test("Anthropic Messages rejects unsupported portable reasoning state versions with 400", async () => {
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 1024,
    messages: [
      { role: "user", content: "hello" },
      {
        role: "assistant",
        content: [
          { type: "thinking", thinking: "earlier reasoning", signature: "dari-ir-v2.e30" },
          { type: "text", text: "earlier answer" },
        ],
      },
      { role: "user", content: "continue" },
    ],
  });

  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body).toMatchObject({
    type: "error",
    error: {
      type: "invalid_request_error",
      message: "Portable reasoning state version is not supported.",
    },
  });
});

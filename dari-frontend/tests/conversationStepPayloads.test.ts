import { expect, test } from "bun:test";

import { loadConversationStepPayloads } from "../src/routes/observability/conversationStepPayloads";

test("keeps the response visible when the retained request cannot be loaded", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: "/response",
    signal: new AbortController().signal,
    loadPayload: async (url) => {
      if (url === "/request") throw new Error("Request object is unavailable");
      return {
        choices: [
          {
            message: {
              content: "The response still loaded.",
            },
          },
        ],
      };
    },
  });

  expect(payloads.request.value).toBeNull();
  expect(payloads.request.error).toBe("Request object is unavailable");
  expect(payloads.response.error).toBeNull();
  expect(payloads.response.value?.text).toBe("The response still loaded.");
});

test("keeps the request visible when the retained response cannot be loaded", async () => {
  const payloads = await loadConversationStepPayloads({
    requestUrl: "/request",
    responseUrl: "/response",
    signal: new AbortController().signal,
    loadPayload: async (url) => {
      if (url === "/response") throw new Error("Response object is unavailable");
      return {
        messages: [{ role: "user", content: "The request still loaded." }],
      };
    },
  });

  expect(payloads.request.error).toBeNull();
  expect(payloads.request.value?.text).toBe("The request still loaded.");
  expect(payloads.response.value).toBeNull();
  expect(payloads.response.error).toBe("Response object is unavailable");
});

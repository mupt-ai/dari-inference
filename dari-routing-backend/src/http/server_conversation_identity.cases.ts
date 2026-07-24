import { expect, test } from "bun:test";

import {
  postChat,
  postResponses,
  testState,
} from "./server_test_fixture";

const CODEX_HEADERS = {
  "thread-id": "019f930c-ba2d-7882-8dda-db915556b698",
  "session-id": "019f930c-ba2d-7882-8dda-db915556b698",
  "x-codex-turn-metadata": JSON.stringify({
    thread_id: "019f930c-ba2d-7882-8dda-db915556b698",
  }),
};
const CODEX_FORK_THREAD_ID = "019f930c-ba2d-7882-8dda-db915556b699";

test("Codex thread identity groups HTTP turns without changing cache affinity", async () => {
  const first = await postResponses({
    model: "dari/routing",
    input: "first turn",
    prompt_cache_key: "codex-cache-key",
  }, CODEX_HEADERS);
  const second = await postResponses({
    model: "dari/routing",
    input: "different full-context turn",
    prompt_cache_key: "codex-cache-key",
  }, {
    ...CODEX_HEADERS,
    "session-id": "different-session-does-not-override-thread",
  });

  expect(first.status).toBe(200);
  expect(second.status).toBe(200);
  const firstBody = await first.json();
  const secondBody = await second.json();
  expect(firstBody.dari_routing.conversation_id).toBe(
    secondBody.dari_routing.conversation_id,
  );
  expect(firstBody.dari_routing.conversation_id).toMatch(
    /^hconv_[0-9a-f]{64}$/,
  );
  expect(firstBody.dari_routing.conversation_id).not.toContain(
    CODEX_HEADERS["thread-id"],
  );
  expect(testState.providerCalls.at(-1)?.sessionId).toBe("codex-cache-key");
});

test("Codex fork threads remain separate even when their session id matches", async () => {
  const first = await postResponses(
    { model: "dari/routing", input: "shared history" },
    {
      "thread-id": CODEX_HEADERS["thread-id"],
      "session-id": "session-tree",
      "x-codex-turn-metadata": JSON.stringify({
        thread_id: CODEX_HEADERS["thread-id"],
      }),
    },
  );
  const fork = await postResponses(
    { model: "dari/routing", input: "shared history" },
    {
      "thread-id": CODEX_FORK_THREAD_ID,
      "session-id": "session-tree",
      "x-codex-turn-metadata": JSON.stringify({
        thread_id: CODEX_FORK_THREAD_ID,
      }),
    },
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await fork.json()).dari_routing.conversation_id,
  );
});

test("Codex rejects conflicting thread identity projections before routing", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: "hello",
    client_metadata: {
      "x-codex-turn-metadata": JSON.stringify({
        thread_id: CODEX_FORK_THREAD_ID,
      }),
      thread_id: CODEX_HEADERS["thread-id"],
    },
  }, CODEX_HEADERS);

  expect(response.status).toBe(400);
  expect(await response.json()).toMatchObject({
    error: {
      message: "Codex thread identity fields must agree.",
      type: "invalid_request_error",
      param: "thread-id",
    },
  });
  expect(testState.providerCalls).toHaveLength(0);
});

test("Chat Completions ignores Codex identity headers", async () => {
  const first = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "first" }] },
    CODEX_HEADERS,
  );
  const second = await postChat(
    { model: "dari/routing", messages: [{ role: "user", content: "second" }] },
    CODEX_HEADERS,
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await second.json()).dari_routing.conversation_id,
  );
});

test("generic Responses thread metadata does not override transcript grouping", async () => {
  const first = await postResponses(
    {
      model: "dari/routing",
      input: "first generic Responses turn",
      client_metadata: { thread_id: CODEX_HEADERS["thread-id"] },
    },
    { "thread-id": CODEX_HEADERS["thread-id"] },
  );
  const second = await postResponses(
    {
      model: "dari/routing",
      input: "unrelated generic Responses turn",
      client_metadata: { thread_id: CODEX_HEADERS["thread-id"] },
    },
    { "thread-id": CODEX_HEADERS["thread-id"] },
  );

  expect((await first.json()).dari_routing.conversation_id).not.toBe(
    (await second.json()).dari_routing.conversation_id,
  );
});

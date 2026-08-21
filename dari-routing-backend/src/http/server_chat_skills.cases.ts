import { expect, test } from "bun:test";

import {
  postChat,
  testState,
} from "./server_test_fixture";

const PI_SKILL = `<skill name="openai-docs" location="/tmp/skills/openai-docs/SKILL.md">
References are relative to /tmp/skills/openai-docs.

Use official OpenAI documentation.
</skill>`;

test("Chat Completions reports exact current-turn Pi-style skill expansions", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: `${PI_SKILL}\n\nexplain streaming` }],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([{
    event_type: "skill_use",
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: "unattributed:name:openai-docs",
    observed_name: "openai-docs",
    skill_version: null,
    evidence_source: "skill_command_expansion",
    ordinal: 0,
  }]);
});

test("Chat Completions does not replay Pi-style skills on tool continuations", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "user", content: PI_SKILL },
      {
        role: "assistant",
        content: null,
        tool_calls: [{
          id: "call_1",
          type: "function",
          function: { name: "read", arguments: '{"path":"README.md"}' },
        }],
      },
      { role: "tool", tool_call_id: "call_1", content: "contents" },
    ],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([]);
});

test("ordinary Chat Completions skill prose is not skill evidence", async () => {
  const response = await postChat({
    model: "dari/routing",
    messages: [{ role: "user", content: "Use the openai-docs skill." }],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([]);
});

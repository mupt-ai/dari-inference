import { expect, test } from "bun:test";

import {
  postChat,
  testState,
} from "./server_test_fixture";

const PI_SKILL = `<skill name="openai-docs" location="/tmp/skills/openai-docs/SKILL.md">
References are relative to /tmp/skills/openai-docs.

Use official OpenAI documentation.
</skill>`;
const PI_SKILL_PATH = "/tmp/skills/openai-docs/SKILL.md";
const PI_SKILL_SYSTEM = `Pi skills:
<available_skills>
  <skill>
    <name>openai-docs</name>
    <description>Use official OpenAI documentation.</description>
    <location>${PI_SKILL_PATH}</location>
  </skill>
</available_skills>`;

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

test("Chat Completions reports Pi automatic skill reads from its exact catalog", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_pi_skill_read",
    usage: { input: 5, output: 2, totalTokens: 7 },
    content: [{
      type: "toolCall",
      id: "call_pi_skill_read",
      name: "read",
      arguments: { path: PI_SKILL_PATH },
    }],
  };
  const response = await postChat({
    model: "dari/routing",
    messages: [
      { role: "system", content: PI_SKILL_SYSTEM },
      { role: "user", content: "Use the matching skill." },
    ],
    tools: [{
      type: "function",
      function: {
        name: "read",
        description: "Read a file.",
        parameters: {
          type: "object",
          properties: { path: { type: "string" } },
          required: ["path"],
        },
      },
    }],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([
    {
      event_type: "skill_use",
      tool_call_id: "call_pi_skill_read",
      exchange_context_hash: expect.any(String),
      capability_id: "unattributed:name:openai-docs",
      observed_name: "openai-docs",
      skill_version: null,
      evidence_source: "skill_tool_activation",
      ordinal: 0,
    },
    {
      event_type: "tool_call",
      tool_call_id: "call_pi_skill_read",
      exchange_context_hash: expect.any(String),
      capability_id: "read",
      observed_name: "read",
      skill_version: null,
      evidence_source: "model_tool_call",
      ordinal: 1,
    },
  ]);
});

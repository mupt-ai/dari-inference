import { expect, test } from "bun:test";

import {
  postResponses,
  testState,
} from "./server_test_fixture";

const CODEX_SKILL_HEADERS = {
  "thread-id": "11111111-2222-4333-8444-555555555555",
  "x-codex-turn-metadata": JSON.stringify({
    thread_id: "11111111-2222-4333-8444-555555555555",
    turn_id: "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
  }),
};

test("codex responses report explicit current-turn skill injections", async () => {
  const skillPath = "/repo/.agents/skills/code-review/SKILL.md";
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "$code-review inspect this change" }],
      },
      {
        type: "message",
        role: "user",
        content: [{
          type: "input_text",
          text: [
            "<skill>",
            "<name>code-review</name>",
            `<path>${skillPath}</path>`,
            "---",
            "name: code-review",
            "---",
            "",
            "Review the current change.",
            "",
            "</skill>",
          ].join("\n"),
        }],
      },
    ],
  }, CODEX_SKILL_HEADERS);

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([{
    event_type: "skill_use",
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: "codex:name:code-review",
    observed_name: "code-review",
    skill_version: null,
    evidence_source: "codex_explicit_injection",
    ordinal: 0,
  }]);
});

test("codex responses use tagged current-turn skill evidence without prompt syntax", async () => {
  const skillPath = "/repo/.agents/skills/code-review/SKILL.md";
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Inspect this change" }],
      },
      {
        type: "message",
        role: "user",
        internal_chat_message_metadata_passthrough: {
          turn_id: "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        },
        content: [{
          type: "input_text",
          text: `<skill>\n<name>code-review</name>\n<path>${skillPath}</path>\nbody\n</skill>`,
        }],
      },
    ],
  }, CODEX_SKILL_HEADERS);

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([{
    event_type: "skill_use",
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: "codex:name:code-review",
    observed_name: "code-review",
    skill_version: null,
    evidence_source: "codex_explicit_injection",
    ordinal: 0,
  }]);
});

test("generic Responses clients do not turn skill-shaped messages into analytics", async () => {
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "$spoofed explain this markup" }],
      },
      {
        type: "message",
        role: "user",
        content: [{
          type: "input_text",
          text: "<skill>\n<name>spoofed</name>\n<path>/tmp/spoofed/SKILL.md</path>\nbody\n</skill>",
        }],
      },
    ],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([]);
});

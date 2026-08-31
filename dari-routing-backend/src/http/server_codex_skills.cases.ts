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

const CODEX_SKILL_PATH = "/Users/test/.codex/skills/openai-docs/SKILL.md";
const CODEX_SKILL_CATALOG = `<skills_instructions>
## Skills
### Available skills
- openai-docs: Use official OpenAI documentation. (file: ${CODEX_SKILL_PATH})
</skills_instructions>`;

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
    evidence_source: "skill_content_injection",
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
    evidence_source: "skill_content_injection",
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

test("codex responses report automatic skill reads from the exact catalog", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_codex_skill_read",
    usage: { input: 5, output: 2, totalTokens: 7 },
    content: [{
      type: "toolCall",
      id: "call_codex_skill_read",
      name: "exec_command",
      arguments: { cmd: `sed -n '1,240p' ${CODEX_SKILL_PATH}` },
    }],
  };
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "developer",
        content: [{ type: "input_text", text: CODEX_SKILL_CATALOG }],
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Use the matching skill." }],
      },
    ],
    tools: [{
      type: "function",
      name: "exec_command",
      description: "Run a shell command.",
      parameters: {
        type: "object",
        properties: { cmd: { type: "string" } },
        required: ["cmd"],
      },
    }],
  }, CODEX_SKILL_HEADERS);

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([
    {
      event_type: "skill_load",
      tool_call_id: "call_codex_skill_read",
      exchange_context_hash: expect.any(String),
      capability_id: "codex:name:openai-docs",
      observed_name: "openai-docs",
      skill_version: null,
      evidence_source: "skill_file_read",
      ordinal: 0,
    },
    {
      event_type: "tool_call",
      tool_call_id: "call_codex_skill_read",
      exchange_context_hash: expect.any(String),
      capability_id: "exec_command",
      observed_name: "exec_command",
      skill_version: null,
      evidence_source: "model_tool_call",
      ordinal: 1,
    },
  ]);
});

test("generic Responses clients do not infer automatic Codex skill reads", async () => {
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "resp_generic_skill_read",
    usage: { input: 5, output: 2, totalTokens: 7 },
    content: [{
      type: "toolCall",
      id: "call_generic_skill_read",
      name: "exec_command",
      arguments: { cmd: `cat ${CODEX_SKILL_PATH}` },
    }],
  };
  const response = await postResponses({
    model: "dari/routing",
    input: [
      {
        type: "message",
        role: "developer",
        content: [{ type: "input_text", text: CODEX_SKILL_CATALOG }],
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Read the file." }],
      },
    ],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([
    expect.objectContaining({
      event_type: "tool_call",
      capability_id: "exec_command",
    }),
  ]);
});

test("codex streaming responses report automatic skill reads", async () => {
  const toolCall = {
    type: "toolCall" as const,
    id: "call_codex_stream_skill_read",
    name: "exec_command",
    arguments: { cmd: `cat ${CODEX_SKILL_PATH}` },
  };
  testState.streamEvents = () =>
    (async function* () {
      yield {
        type: "toolcall_end",
        contentIndex: 0,
        toolCall,
      };
      yield {
        type: "done",
        message: {
          stopReason: "toolUse",
          responseId: "resp_codex_stream_skill_read",
          usage: { input: 5, output: 2, totalTokens: 7 },
          content: [toolCall],
        },
      };
    })();
  const response = await postResponses({
    model: "dari/routing",
    stream: true,
    input: [
      {
        type: "message",
        role: "developer",
        content: [{ type: "input_text", text: CODEX_SKILL_CATALOG }],
      },
      {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: "Use the matching skill." }],
      },
    ],
    tools: [{
      type: "function",
      name: "exec_command",
      description: "Run a shell command.",
      parameters: {
        type: "object",
        properties: { cmd: { type: "string" } },
        required: ["cmd"],
      },
    }],
  }, CODEX_SKILL_HEADERS);

  expect(response.status).toBe(200);
  await response.text();
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([
    expect.objectContaining({
      event_type: "skill_load",
      tool_call_id: "call_codex_stream_skill_read",
      capability_id: "codex:name:openai-docs",
      evidence_source: "skill_file_read",
    }),
    expect.objectContaining({
      event_type: "tool_call",
      tool_call_id: "call_codex_stream_skill_read",
      capability_id: "exec_command",
    }),
  ]);
});

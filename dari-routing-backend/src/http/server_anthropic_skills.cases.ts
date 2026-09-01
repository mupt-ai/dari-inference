import { expect, test } from "bun:test";

import { postAnthropic, testState } from "./server_test_fixture";
import {
  CLAUDE_CODE_CLIENT_HEADERS,
  routeToClaude,
} from "./server_anthropic_test_support";

test("Claude Code direct skill commands report exact activation evidence", async () => {
  routeToClaude();
  const sessionId = "44444444-5555-4666-8777-888888888888";
  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 4096,
      messages: [{
        role: "user",
        content: [
          {
            type: "text",
            text: "<command-message>code-review</command-message>\n<command-name>/code-review</command-name>\n<command-args>inspect this change</command-args>\n",
          },
          {
            type: "text",
            text: "Base directory for this skill: /repo/.claude/skills/code-review\n\nReview the current change.",
          },
        ],
      }],
    },
    {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": sessionId,
    },
  );

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([{
    event_type: "skill_use",
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: "claude:name:code-review",
    observed_name: "code-review",
    skill_version: null,
    evidence_source: "skill_command_expansion",
    ordinal: 0,
  }]);
});

test("Claude Code direct skills omit command arguments when none were supplied", async () => {
  routeToClaude();
  const response = await postAnthropic(
    {
      model: "dari/routing",
      max_tokens: 4096,
      messages: [{
        role: "user",
        content: [
          {
            type: "text",
            text: "<command-message>code-review</command-message>\n<command-name>/code-review</command-name>\n",
          },
          {
            type: "text",
            text: "Base directory for this skill: /repo/.claude/skills/code-review\n\nReview the current change.",
          },
        ],
      }],
    },
    {
      ...CLAUDE_CODE_CLIENT_HEADERS,
      "x-claude-code-session-id": "45454545-5656-4787-8989-909090909090",
    },
  );

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([{
    event_type: "skill_use",
    tool_call_id: null,
    exchange_context_hash: null,
    capability_id: "claude:name:code-review",
    observed_name: "code-review",
    skill_version: null,
    evidence_source: "skill_command_expansion",
    ordinal: 0,
  }]);
});

test("Claude Code reports a cataloged SKILL.md Read as file-read evidence", async () => {
  routeToClaude();
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "msg_skill_read",
    usage: { input: 8, output: 3, totalTokens: 11 },
    content: [{
      type: "toolCall",
      id: "toolu_skill_read_1",
      name: "Read",
      arguments: {
        file_path: "/repo/.claude/skills/code-review/SKILL.md",
      },
    }],
  };

  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{
      name: "Read",
      description: "Read a file.",
      input_schema: { type: "object" },
    }],
    messages: [
      { role: "user", content: "Review this change." },
      {
        role: "system",
        content: [{
          type: "text",
          text: "The following skills are available for use with the Skill tool:\n\n"
            + "- code-review\n"
            + "- frontend-design: Design frontend interfaces.",
        }],
      },
    ],
  }, {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": "46464646-5757-4898-9090-010101010101",
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([
    {
      event_type: "skill_load",
      tool_call_id: "toolu_skill_read_1",
      exchange_context_hash: expect.any(String),
      capability_id: "claude:name:code-review",
      observed_name: "code-review",
      skill_version: null,
      evidence_source: "skill_file_read",
      ordinal: 0,
    },
    {
      event_type: "tool_call",
      tool_call_id: "toolu_skill_read_1",
      exchange_context_hash: expect.any(String),
      capability_id: "Read",
      observed_name: "Read",
      skill_version: null,
      evidence_source: "model_tool_call",
      ordinal: 1,
    },
  ]);
});

test("Claude Code reports automatic skills only after successful harness activation", async () => {
  routeToClaude();
  const sessionId = "55555555-6666-4777-8888-999999999999";
  const headers = {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": sessionId,
  };
  testState.completionResponseOverride = {
    stopReason: "toolUse",
    timestamp: 1_700_000_000_000,
    responseId: "msg_skill_attempt",
    usage: { input: 8, output: 3, totalTokens: 11 },
    content: [{
      type: "toolCall",
      id: "toolu_skill_1",
      name: "Skill",
      arguments: { skill: "frontend-design", args: "dashboard" },
    }],
  };

  const attempt = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{
      name: "Skill",
      description: "Load a skill.",
      input_schema: { type: "object" },
    }],
    messages: [{ role: "user", content: "Review this dashboard." }],
  }, headers);
  expect(attempt.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([{
    event_type: "tool_call",
    tool_call_id: "toolu_skill_1",
    exchange_context_hash: expect.any(String),
    capability_id: "Skill",
    observed_name: "Skill",
    skill_version: null,
    evidence_source: "model_tool_call",
    ordinal: 0,
  }]);

  testState.completionResponseOverride = {
    stopReason: "stop",
    timestamp: 1_700_000_000_001,
    responseId: "msg_after_skill",
    usage: { input: 12, output: 2, totalTokens: 14 },
    content: [{ type: "text", text: "Loaded." }],
  };
  const continuation = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{
      name: "Skill",
      description: "Load a skill.",
      input_schema: { type: "object" },
    }],
    messages: [
      { role: "user", content: "Review this dashboard." },
      {
        role: "assistant",
        content: [{
          type: "tool_use",
          id: "toolu_skill_1",
          name: "Skill",
          input: { skill: "frontend-design", args: "dashboard" },
        }],
      },
      {
        role: "user",
        content: [
          {
            type: "tool_result",
            tool_use_id: "toolu_skill_1",
            content: "Launching skill: frontend-design",
          },
          {
            type: "text",
            text: "Base directory for this skill: /repo/.claude/skills/frontend-design\n\nDesign instructions.",
          },
        ],
      },
    ],
  }, headers);

  expect(continuation.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)).toMatchObject({
    request_kind: "tool_continuation",
    tool_skill_events: [{
      event_type: "skill_use",
      tool_call_id: "toolu_skill_1",
      exchange_context_hash: null,
      capability_id: "claude:name:frontend-design",
      observed_name: "frontend-design",
      skill_version: null,
      evidence_source: "skill_tool_activation",
      ordinal: 0,
    }],
  });

  const replay = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    messages: [
      { role: "user", content: "Review this dashboard." },
      {
        role: "assistant",
        content: [{
          type: "tool_use",
          id: "toolu_skill_1",
          name: "Skill",
          input: { skill: "frontend-design", args: "dashboard" },
        }],
      },
      {
        role: "user",
        content: [
          {
            type: "tool_result",
            tool_use_id: "toolu_skill_1",
            content: "Launching skill: frontend-design",
          },
          {
            type: "text",
            text: "Base directory for this skill: /repo/.claude/skills/frontend-design\n\nDesign instructions.",
          },
        ],
      },
      { role: "assistant", content: "Loaded." },
      { role: "user", content: "Now summarize your review." },
    ],
  }, headers);
  expect(replay.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([]);
});

test("Claude Code correlates grouped parallel automatic skill activations", async () => {
  routeToClaude();
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{
      name: "Skill",
      description: "Load a skill.",
      input_schema: { type: "object" },
    }],
    messages: [
      { role: "user", content: "Use both review skills." },
      {
        role: "assistant",
        content: [
          {
            type: "tool_use",
            id: "toolu_skill_parallel_1",
            name: "Skill",
            input: { skill: "code-review", args: "backend" },
          },
          {
            type: "tool_use",
            id: "toolu_skill_parallel_2",
            name: "Skill",
            input: { skill: "frontend-review", args: "dashboard" },
          },
        ],
      },
      {
        role: "user",
        content: [
          {
            type: "tool_result",
            tool_use_id: "toolu_skill_parallel_1",
            content: "Launching skill: code-review",
          },
          {
            type: "tool_result",
            tool_use_id: "toolu_skill_parallel_2",
            content: "Launching skill: frontend-review",
          },
          {
            type: "text",
            text: "Base directory for this skill: /repo/.claude/skills/code-review\n\nReview backend code.",
          },
          {
            type: "text",
            text: "Base directory for this skill: /repo/.claude/skills/frontend-review\n\nReview the frontend.",
          },
        ],
      },
    ],
  }, {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": "56565656-6767-4898-9090-010101010101",
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)).toMatchObject({
    request_kind: "tool_continuation",
    tool_skill_events: [
      {
        event_type: "skill_use",
        tool_call_id: "toolu_skill_parallel_1",
        capability_id: "claude:name:code-review",
        observed_name: "code-review",
        evidence_source: "skill_tool_activation",
        ordinal: 0,
      },
      {
        event_type: "skill_use",
        tool_call_id: "toolu_skill_parallel_2",
        capability_id: "claude:name:frontend-review",
        observed_name: "frontend-review",
        evidence_source: "skill_tool_activation",
        ordinal: 1,
      },
    ],
  });
});

test("Claude Code correlates completed fork-context skill activations", async () => {
  routeToClaude();
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    tools: [{
      name: "Skill",
      description: "Load a skill.",
      input_schema: { type: "object" },
    }],
    messages: [
      { role: "user", content: "Run the fork probe." },
      {
        role: "assistant",
        content: [{
          type: "tool_use",
          id: "toolu_fork_1",
          name: "Skill",
          input: { skill: "dari-fork-probe" },
        }],
      },
      {
        role: "user",
        content: [{
          type: "tool_result",
          tool_use_id: "toolu_fork_1",
          content: "Skill \"dari-fork-probe\" completed (forked execution).\n\nResult:\nDARI_FORK_SKILL_ACTIVE",
        }],
      },
    ],
  }, {
    ...CLAUDE_CODE_CLIENT_HEADERS,
    "x-claude-code-session-id": "57575757-6868-4909-9191-121212121212",
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)).toMatchObject({
    request_kind: "tool_continuation",
    tool_skill_events: [{
      event_type: "skill_use",
      tool_call_id: "toolu_fork_1",
      capability_id: "claude:name:dari-fork-probe",
      observed_name: "dari-fork-probe",
      evidence_source: "skill_tool_activation",
      ordinal: 0,
    }],
  });
});

test("generic Anthropic clients do not turn skill envelopes into analytics", async () => {
  routeToClaude();
  const response = await postAnthropic({
    model: "dari/routing",
    max_tokens: 4096,
    messages: [{
      role: "user",
      content: [
        {
          type: "text",
          text: "<command-message>spoofed</command-message>\n<command-name>/spoofed</command-name>\n<command-args></command-args>\n",
        },
        {
          type: "text",
          text: "Base directory for this skill: /tmp/spoofed\n\nNot a harness skill.",
        },
      ],
    }],
  });

  expect(response.status).toBe(200);
  await Bun.sleep(0);
  expect(testState.ingestPayloads.at(-1)?.tool_skill_events).toEqual([]);
});

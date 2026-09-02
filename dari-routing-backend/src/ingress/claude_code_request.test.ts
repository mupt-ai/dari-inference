import { expect, test } from "bun:test";

import { claudeCodeRequestPurpose } from "./claude_code_request";

test("Claude Code title requests are classified from their structural schema", () => {
  const titlePayload = {
    output_config: {
      format: {
        type: "json_schema",
        schema: {
          type: "object",
          properties: { title: { type: "string" } },
          required: ["title"],
          additionalProperties: false,
        },
      },
    },
    tools: [],
  };
  expect(claudeCodeRequestPurpose(titlePayload)).toBe("conversation_title");
  expect(
    claudeCodeRequestPurpose({
      ...titlePayload,
      thinking: { type: "disabled" },
    }),
  ).toBe("conversation_title");
  expect(
    claudeCodeRequestPurpose({
      ...titlePayload,
      thinking: { type: "adaptive" },
    }),
  ).toBeUndefined();
  expect(
    claudeCodeRequestPurpose({ ...titlePayload, thinking: null }),
  ).toBeUndefined();
  expect(
    claudeCodeRequestPurpose({
      ...titlePayload,
      tools: [{ name: "Read" }],
    }),
  ).toBeUndefined();
});

test("Claude Code auto-mode security checks are classified structurally", () => {
  const securityCheck = {
    system: [
      { type: "text", text: "x-anthropic-billing-header: cc_version=2.1.252;" },
      {
        type: "text",
        text: "You are a security monitor for autonomous AI coding agents.\n\n## Context",
      },
    ],
    thinking: { type: "disabled" },
    max_tokens: 8192,
    messages: [
      { role: "user", content: "User configuration" },
      { role: "user", content: "<transcript>tool call</transcript>" },
    ],
  };

  expect(claudeCodeRequestPurpose(securityCheck)).toBe("security_check");
  expect(
    claudeCodeRequestPurpose({
      ...securityCheck,
      thinking: { type: "adaptive" },
    }),
  ).toBeUndefined();
  expect(
    claudeCodeRequestPurpose({
      ...securityCheck,
      tools: [{ name: "Bash" }],
    }),
  ).toBeUndefined();
  expect(
    claudeCodeRequestPurpose({
      ...securityCheck,
      system: [{ type: "text", text: "You are a coding agent." }],
    }),
  ).toBeUndefined();
});

test("Claude Code tool-result messages are classified as continuations", () => {
  expect(
    claudeCodeRequestPurpose({
      messages: [
        { role: "user", content: "Read README." },
        {
          role: "assistant",
          content: [{ type: "tool_use", id: "toolu_1", name: "Read" }],
        },
        {
          role: "user",
          content: [
            {
              type: "tool_result",
              tool_use_id: "toolu_1",
              content: "README contents",
            },
            {
              type: "text",
              text: "<system-reminder>Continue the task.</system-reminder>",
            },
          ],
        },
      ],
      tools: [{ name: "Read" }],
    }),
  ).toBe("tool_continuation");
});

test("Claude Code user messages remain normal requests", () => {
  expect(
    claudeCodeRequestPurpose({
      messages: [
        {
          role: "user",
          content: [{ type: "text", text: "Continue after the tool result." }],
        },
      ],
      tools: [{ name: "Read" }],
    }),
  ).toBeUndefined();
});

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
    claudeCodeRequestPurpose({ ...titlePayload, thinking: null }),
  ).toBeUndefined();
  expect(
    claudeCodeRequestPurpose({
      ...titlePayload,
      tools: [{ name: "Read" }],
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

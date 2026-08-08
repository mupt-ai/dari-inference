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

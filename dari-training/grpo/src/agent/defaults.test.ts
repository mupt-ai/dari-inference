import { describe, expect, it } from "vitest";

import { agentInstructions, DEFAULT_AGENT_INSTRUCTIONS } from "./defaults.js";

describe("agentInstructions", () => {
  it("appends project context files the way pi renders them", () => {
    expect(agentInstructions([])).toBe(DEFAULT_AGENT_INSTRUCTIONS);
    expect(
      agentInstructions([
        { path: "/AGENTS.md", content: "root rules" },
        { path: "/app/AGENTS.md", content: "repo rules" },
      ]),
    ).toBe(
      `${DEFAULT_AGENT_INSTRUCTIONS}\n\nProject-specific instructions and guidelines:\n\n` +
        '<project_instructions path="/AGENTS.md">\nroot rules\n</project_instructions>\n\n' +
        '<project_instructions path="/app/AGENTS.md">\nrepo rules\n</project_instructions>',
    );
  });
});

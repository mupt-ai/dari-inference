import { expect, test } from "bun:test";
import { AGENT_TOOLS, buildAgentSnippet, DARI_CLI_INSTALL_COMMAND } from "../src/components/onboarding/onboardingConfig";

test("copies installation and launcher without display prompts or blank lines", () => {
  expect(AGENT_TOOLS.map(({ value }) => buildAgentSnippet(value))).toEqual(
    ["claude", "codex", "opencode", "pi", "setup claude --desktop", "setup codex --desktop"].map((command) => `${DARI_CLI_INSTALL_COMMAND}\ndari ${command}`),
  );
});

import { expect, test } from "bun:test";
import { AGENT_TOOLS, buildAgentSnippet, DARI_CLI_INSTALL_COMMAND, onboardingSteps } from "../src/components/onboarding/onboardingConfig";

test("agent setup skips manual API setup", () => {
  expect(onboardingSteps("agents").map(({ key }) => key)).toEqual(["welcome", "agents", "next"]);
  expect(onboardingSteps("api").map(({ key }) => key)).toEqual(["welcome", "key", "request", "next"]);
});

test("copies installation and launcher without display prompts or blank lines", () => {
  expect(AGENT_TOOLS.map(({ value }) => buildAgentSnippet(value))).toEqual(
    ["claude", "codex", "pi", "claude --setup", "codex --setup"].map((command) => `${DARI_CLI_INSTALL_COMMAND}\ndari ${command}`),
  );
});

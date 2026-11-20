import { expect, test } from "bun:test";

import { planDetail, planName, type LinkPlan } from "../src/lib/linkPlans";

const plan = (overrides: Partial<LinkPlan>): LinkPlan => ({
  id: "cred_1",
  kind: "openai_codex",
  title: "ChatGPT",
  plan: "ChatGPT Plus/Pro",
  label: null,
  account_email: null,
  serves: "any_app",
  ...overrides,
});

test("a plan goes by its account or label, else its kind", () => {
  expect(planName(plan({ label: "me@example.test" }))).toBe("me@example.test");
  expect(planName(plan({}))).toBe("ChatGPT");
});

test("a plan limited to one client says so", () => {
  expect(planDetail(plan({}))).toBe("ChatGPT Plus/Pro");
  expect(
    planDetail(plan({ kind: "anthropic_claude_code", plan: "Claude Pro/Max", serves: "claude_code_only" })),
  ).toBe("Claude Pro/Max · Claude Code Only");
});

import { expect, test } from "bun:test";

import { planName, type LinkPlan } from "../src/lib/linkPlans";

const plan = (overrides: Partial<LinkPlan>): LinkPlan => ({
  id: "cred_1",
  kind: "vercel_token_pass",
  title: "Vercel Token Pass",
  plan: "Vercel Token Pass",
  label: null,
  account_email: null,
  ...overrides,
});

test("a plan goes by its account or label, else its kind", () => {
  expect(planName(plan({ label: "me@example.test" }))).toBe("me@example.test");
  expect(planName(plan({}))).toBe("Vercel Token Pass");
});

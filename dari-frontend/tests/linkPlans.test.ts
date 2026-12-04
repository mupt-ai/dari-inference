import { expect, test } from "bun:test";

import { planName, windowLabel, type LinkPlan } from "../src/lib/linkPlans";

const plan = (overrides: Partial<LinkPlan>): LinkPlan => ({
  id: "cred_1",
  kind: "vercel_token_pass",
  title: "Vercel Token Pass",
  plan: "Vercel Token Pass",
  label: null,
  account_email: null,
  unavailable_until: null,
  usage: [],
  ...overrides,
});

test("a plan goes by its account or label, else its kind", () => {
  expect(planName(plan({ label: "me@example.test" }))).toBe("me@example.test");
  expect(planName(plan({}))).toBe("Vercel Token Pass");
});

test("a quota window is named for its length and model family", () => {
  const window = { utilization: 0.5, resets_at: "2026-12-05T00:00:00Z" };
  expect(windowLabel({ ...window, window_minutes: 300 })).toBe("5 Hour");
  expect(windowLabel({ ...window, window_minutes: 10080 })).toBe("Weekly");
  expect(windowLabel({ ...window, window_minutes: 43200 })).toBe("Monthly");
  expect(
    windowLabel({ ...window, window_minutes: 10080, model_family: "fable" }),
  ).toBe("Claude Fable Weekly");
});

import { expect, test } from "bun:test";

import { savingsRate } from "../src/routes/observability/activityMetrics";

test("savingsRate divides savings by the counterfactual total", () => {
  // Spent $25 while the most-expensive replay would have cost $100.
  expect(savingsRate(25, 75)).toBeCloseTo(0.75);
  expect(savingsRate(90, 10)).toBeCloseTo(0.1);
});

test("savingsRate handles negative savings", () => {
  // Routing cost more than the counterfactual: negative share.
  expect(savingsRate(110, -10)).toBeCloseTo(-0.1);
});

test("savingsRate is null without an estimate or meaningful denominator", () => {
  expect(savingsRate(25, null)).toBeNull();
  expect(savingsRate(0, 0)).toBeNull();
  // Degenerate: negative counterfactual can't be a share.
  expect(savingsRate(5, -10)).toBeNull();
});

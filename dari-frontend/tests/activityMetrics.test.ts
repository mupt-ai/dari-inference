import { expect, test } from "bun:test";

import {
  activityFilterOptionsNowMs,
  activityRefreshIntervalMs,
  formatSkillActivityCounts,
  resolveTimeRange,
  savingsRate,
} from "../src/routes/observability/activityMetrics";

test("activity ranges align live requests to minute boundaries", () => {
  const nowMs = Date.parse("2026-08-31T18:35:47.123Z");
  const range = resolveTimeRange(
    { range: "15m", rangeStart: null, rangeEnd: null },
    nowMs,
  );

  expect(range.endMs).toBe(Date.parse("2026-08-31T18:36:00.000Z"));
  expect(range.startMs).toBe(Date.parse("2026-08-31T18:21:00.000Z"));
});

test("long and custom activity ranges do not poll automatically", () => {
  expect(activityRefreshIntervalMs("15m")).toBe(60_000);
  expect(activityRefreshIntervalMs("1w")).toBe(60_000);
  expect(activityRefreshIntervalMs("1mo")).toBeNull();
  expect(activityRefreshIntervalMs("1y")).toBeNull();
  expect(activityRefreshIntervalMs("custom")).toBeNull();
});

test("filter option ranges advance every fifteen minutes", () => {
  expect(
    activityFilterOptionsNowMs(Date.parse("2026-08-31T18:44:59.999Z")),
  ).toBe(Date.parse("2026-08-31T18:30:00.000Z"));
  expect(
    activityFilterOptionsNowMs(Date.parse("2026-08-31T18:45:00.000Z")),
  ).toBe(Date.parse("2026-08-31T18:45:00.000Z"));
});

test("formatSkillActivityCounts preserves both counts and can omit zeros", () => {
  expect(formatSkillActivityCounts(1, 2)).toBe("1 Use · 2 File Reads");
  expect(formatSkillActivityCounts(0, 1, true)).toBe("1 File Read");
  expect(formatSkillActivityCounts(2, 0, true)).toBe("2 Uses");
  expect(formatSkillActivityCounts(0, 0, true)).toBe("0 Uses · 0 File Reads");
});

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

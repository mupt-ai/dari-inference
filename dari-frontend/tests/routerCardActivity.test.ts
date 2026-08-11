import { expect, test } from "bun:test";

import {
  formatRouterMessageCount,
  formatRouterUsd,
  hasRouterActivity,
  routerCardActivityRange,
  routerMessageVolumeBuckets,
} from "../src/lib/routerCardActivity";
import type { RoutingActivityRouterSummary } from "../src/lib/routingActivity";

function activityFixture(): RoutingActivityRouterSummary {
  return {
    router_id: "rtr_123",
    messages_sent: 6,
    completed_requests: 5,
    provider_error_requests: 1,
    selector_error_requests: 0,
    aborted_requests: 0,
    provider_spend_usd: "0.006",
    savings_vs_most_expensive_usd: "0.014",
    series: [
      { bucket_start: "2026-08-10T00:00:00Z", messages_sent: 2 },
      { bucket_start: "2026-08-10T02:00:00Z", messages_sent: 4 },
    ],
  };
}

test("builds a fixed trailing 24-hour Activity range", () => {
  const range = routerCardActivityRange(Date.parse("2026-08-11T00:00:00Z"));

  expect(range.start.toISOString()).toBe("2026-08-10T00:00:00.000Z");
  expect(range.end.toISOString()).toBe("2026-08-11T00:00:00.000Z");
});

test("fills missing router volume buckets with zero", () => {
  expect(
    routerMessageVolumeBuckets(
      activityFixture(),
      "2026-08-10T00:00:00Z",
      3600,
      4,
    ),
  ).toEqual([2, 0, 4, 0]);
});

test("treats tool-only routing rows as activity", () => {
  const activity = activityFixture();
  activity.messages_sent = 0;
  activity.completed_requests = 1;

  expect(hasRouterActivity(activity)).toBe(true);
  expect(hasRouterActivity(null)).toBe(false);
});

test("formats compact request and currency metrics", () => {
  expect(formatRouterMessageCount(18_420)).toBe("18.4K");
  expect(formatRouterUsd("1.618")).toBe("$1.62");
  expect(formatRouterUsd("0.00925")).toBe("$0.0093");
  expect(formatRouterUsd("0")).toBe("$0.000");
  expect(formatRouterUsd("-0.002")).toBe("-$0.002");
  expect(formatRouterUsd("not-a-number")).toBe("—");
});

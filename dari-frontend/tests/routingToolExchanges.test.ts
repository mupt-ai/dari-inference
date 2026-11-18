import { expect, mock, test } from "bun:test";

const requestedPaths: string[] = [];
const activityParams = await import("../src/lib/routingActivityParams");
const activitySources = await import("../src/lib/routingActivitySources");

mock.module("@/lib/api", () => ({
  activityFetch: (path: string) => {
    requestedPaths.push(path);
    return Promise.resolve({});
  },
}));
mock.module("@/lib/routingActivity", () => ({
  routingActivityParams: activityParams.routingActivityParams,
}));
mock.module("@/lib/routingActivitySources", () => activitySources);

const { getRoutingToolExchanges } = await import(
  "../src/lib/routingToolExchanges"
);

test("serializes a bounded capability-scoped exchange query without totals", async () => {
  requestedPaths.length = 0;

  await getRoutingToolExchanges("org with space", {
    start: new Date("2026-08-20T00:00:00.000Z"),
    end: new Date("2026-08-21T00:00:00.000Z"),
    sourceProtocols: ["openai_responses", "anthropic_messages"],
    states: ["matched", "unmatched_call"],
    capabilityId: "functions.bash",
    includeTotal: false,
    limit: 20,
    offset: 40,
  });

  const url = new URL(requestedPaths[0], "http://activity.test");
  expect(url.pathname).toBe(
    "/v1/organizations/org%20with%20space/routing/activity/tool-exchanges",
  );
  expect(url.searchParams.get("source_scope")).toBe(
    "openai_responses,anthropic_messages",
  );
  expect(url.searchParams.getAll("exchange_state")).toEqual([
    "matched",
    "unmatched_call",
  ]);
  expect(url.searchParams.get("capability_id")).toBe("functions.bash");
  expect(url.searchParams.get("include_total")).toBe("false");
  expect(url.searchParams.get("limit")).toBe("20");
  expect(url.searchParams.get("offset")).toBe("40");
});

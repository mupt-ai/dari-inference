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

const {
  getRoutingToolSkillActivity,
  getRoutingToolSkillDetail,
  getRoutingToolSkillInventory,
} = await import("../src/lib/routingToolSkills");

const common = {
  start: new Date("2026-07-20T00:00:00.000Z"),
  end: new Date("2026-07-21T00:00:00.000Z"),
};

test("serializes the selected source protocols for every Tools and Skills endpoint", async () => {
  requestedPaths.length = 0;

  await getRoutingToolSkillActivity("org_123", {
    ...common,
    mode: "skills",
    bucketSeconds: 900,
    sourceProtocols: ["openai_chat"],
    seriesMetric: "activity",
  });
  await getRoutingToolSkillInventory("org_123", {
    ...common,
    mode: "skills",
    sourceProtocols: ["openai_responses", "anthropic_messages"],
    search: "journal",
    sortBy: "uses",
    sortDirection: "desc",
    limit: 20,
    offset: 0,
  });
  await getRoutingToolSkillDetail("org_123", {
    ...common,
    mode: "tools",
    capabilityId: "read_file",
    bucketSeconds: 900,
    sourceProtocols: [
      "openai_chat",
      "openai_responses",
      "anthropic_messages",
      "gemini_generate_content",
    ],
  });

  expect(requestedPaths).toHaveLength(3);
  expect(pathParts(requestedPaths[0])).toEqual({
    pathname: "/v1/organizations/org_123/routing/activity/tools-skills",
    sourceScope: "openai_chat",
    seriesMetric: "activity",
  });
  expect(pathParts(requestedPaths[1])).toEqual({
    pathname: "/v1/organizations/org_123/routing/activity/tools-skills/inventory",
    sourceScope: "openai_responses,anthropic_messages",
    seriesMetric: null,
  });
  expect(pathParts(requestedPaths[2])).toEqual({
    pathname: "/v1/organizations/org_123/routing/activity/tools-skills/detail",
    sourceScope: "all",
    seriesMetric: null,
  });
});

test("serializes more than five explicitly selected tool series", async () => {
  requestedPaths.length = 0;
  const seriesIds = [
    "bash",
    "read",
    "edit",
    "grep",
    "write",
    "find",
    "list_tasks",
  ];

  await getRoutingToolSkillActivity("org_123", {
    ...common,
    mode: "tools",
    bucketSeconds: 900,
    sourceProtocols: ["openai_chat"],
    seriesMetric: "uses",
    seriesIds,
  });

  const url = new URL(requestedPaths[0], "http://activity.test");
  expect(url.searchParams.getAll("series_id")).toEqual(seriesIds);
});

function pathParts(path: string): {
  pathname: string;
  sourceScope: string | null;
  seriesMetric: string | null;
} {
  const url = new URL(path, "http://activity.test");
  return {
    pathname: url.pathname,
    sourceScope: url.searchParams.get("source_scope"),
    seriesMetric: url.searchParams.get("series_metric"),
  };
}

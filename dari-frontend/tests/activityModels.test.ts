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
mock.module("@/lib/routingActivityParams", () => activityParams);
mock.module("@/lib/routingActivitySources", () => activitySources);

const { getRoutingActivityModels } = await import(
  "../src/lib/routingActivity"
);

test("serializes the selected source protocols in Models requests", async () => {
  requestedPaths.length = 0;
  const common = {
    start: new Date("2026-07-20T00:00:00.000Z"),
    end: new Date("2026-07-21T00:00:00.000Z"),
  };

  await getRoutingActivityModels("org_123", {
    ...common,
    sourceProtocols: ["openai_responses", "anthropic_messages"],
  });
  await getRoutingActivityModels("org_123", {
    ...common,
    sourceProtocols: ["openai_chat", "openai_responses", "anthropic_messages", "gemini_generate_content"],
  });
  await getRoutingActivityModels("org_123", {
    ...common,
    sourceProtocols: [],
  });

  expect(requestedPaths).toHaveLength(3);
  expect(sourceScope(requestedPaths[0])).toBe(
    "openai_responses,anthropic_messages",
  );
  expect(sourceScope(requestedPaths[1])).toBe("all");
  expect(sourceScope(requestedPaths[2])).toBe("none");
});

function sourceScope(path: string): string | null {
  return new URL(path, "http://activity.test").searchParams.get("source_scope");
}

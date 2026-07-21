import { expect, test } from "bun:test";

import {
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
  routingQueryFilters,
} from "../src/routes/observability/activityFilterParams";

test("round-trips Activity filters and removes duplicate selections", () => {
  const filters = activityFiltersFromSearchParams(
    new URLSearchParams([
      ["range", "custom"],
      ["start", "2026-07-01T00:00:00.000Z"],
      ["end", "2026-07-02T00:00:00.000Z"],
      ["router", "rtr_123"],
      ["identity", "person:usr_1"],
      ["identity", "person:usr_1"],
      ["identity", " key:oak_1 "],
      ["model", "openai/gpt-5.5"],
      ["model", "openai/gpt-5.5"],
      ["provider", "openai"],
      ["status", "provider_error"],
    ]),
  );

  expect(filters.peopleOrKeys).toEqual(["person:usr_1", "key:oak_1"]);
  expect(filters.models).toEqual(["openai/gpt-5.5"]);
  expect(activityFiltersFromSearchParams(activityFilterSearchParams(filters))).toEqual(
    filters,
  );
});

test("falls back from malformed ranges and unsupported statuses", () => {
  const filters = activityFiltersFromSearchParams(
    new URLSearchParams({
      range: "custom",
      start: "not-a-date",
      end: "2026-07-02T00:00:00.000Z",
      status: "unknown",
    }),
  );

  expect(filters.range).toBe("1w");
  expect(filters.rangeStart).toBeNull();
  expect(filters.rangeEnd).toBeNull();
  expect(filters.status).toBe("all");
});

test("maps people and key selections to separate backend filters", () => {
  const query = routingQueryFilters(
    {
      range: "1w",
      rangeStart: null,
      rangeEnd: null,
      routerId: "rtr_123",
      peopleOrKeys: ["person:usr_1", "key:oak_1", "person:usr_2"],
      models: ["openai/gpt-5.5"],
      provider: "openai",
      status: "completed",
    },
    { startMs: 0, endMs: 60_000 },
  );

  expect(query.userIds).toEqual(["usr_1", "usr_2"]);
  expect(query.apiKeyIds).toEqual(["oak_1"]);
  expect(query.routerId).toBe("rtr_123");
  expect(query.status).toBe("completed");
});

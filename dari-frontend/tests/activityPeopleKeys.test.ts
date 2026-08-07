import { expect, test } from "bun:test";

import {
  routingActivityPeopleKeysParams,
  routingActivityPeopleSeriesParams,
} from "../src/lib/routingPeopleActivityParams";
import {
  IDENTITY_SORT_DEFAULTS,
  nextIdentitySort,
} from "../src/routes/observability/peopleKeysRows";

test("serializes bounded People & Keys query controls", () => {
  const params = routingActivityPeopleKeysParams({
    start: new Date("2026-07-20T00:00:00.000Z"),
    end: new Date("2026-07-21T00:00:00.000Z"),
    routerId: "rtr_123",
    apiKeyIds: ["oak_1"],
    userIds: ["usr_1"],
    models: ["openai/gpt-5.5"],
    provider: "openai",
    status: "completed",
    sourceProtocols: ["openai_responses", "anthropic_messages"],
    search: "Ada",
    identityScope: "people",
    sortBy: "messages",
    sortDirection: "asc",
    limit: 20,
    offset: 40,
  });

  expect(params.has("bucket_seconds")).toBeFalse();
  expect(params.get("search")).toBe("Ada");
  expect(params.get("identity_scope")).toBe("people");
  expect(params.get("sort_by")).toBe("messages");
  expect(params.get("sort_direction")).toBe("asc");
  expect(params.get("limit")).toBe("20");
  expect(params.get("offset")).toBe("40");
  expect(params.has("comparison_user_id")).toBeFalse();
  expect(params.getAll("api_key_id")).toEqual(["oak_1"]);
  expect(params.getAll("user_id")).toEqual(["usr_1"]);
  expect(params.get("source_scope")).toBe(
    "openai_responses,anthropic_messages",
  );
});

test("omits optional People & Keys defaults from the request", () => {
  const params = routingActivityPeopleKeysParams({
    start: new Date("2026-07-20T00:00:00.000Z"),
    end: new Date("2026-07-21T00:00:00.000Z"),
    identityScope: "all",
    sortBy: "last_active",
    sortDirection: "desc",
    sourceProtocols: ["openai_chat", "openai_responses", "anthropic_messages"],
  });

  expect(params.has("identity_scope")).toBeFalse();
  expect(params.has("sort_by")).toBeFalse();
  expect(params.has("sort_direction")).toBeFalse();
});

test("serializes People comparison independently from identity pagination", () => {
  const params = routingActivityPeopleSeriesParams({
    start: new Date("2026-07-20T00:00:00.000Z"),
    end: new Date("2026-07-21T00:00:00.000Z"),
    bucketSeconds: 1800,
    models: ["openai/gpt-5.5"],
    comparisonUserIds: ["usr_1", "usr_2"],
    sourceProtocols: ["anthropic_messages"],
  });

  expect(params.get("bucket_seconds")).toBe("1800");
  expect(params.getAll("comparison_user_id")).toEqual(["usr_1", "usr_2"]);
  expect(params.getAll("model")).toEqual(["openai/gpt-5.5"]);
  expect(params.get("source_scope")).toBe("anthropic_messages");
  expect(params.has("search")).toBeFalse();
  expect(params.has("offset")).toBeFalse();
});

test("uses the established default direction when changing sort columns", () => {
  expect(
    nextIdentitySort({ column: "lastActive", direction: "desc" }, "identity"),
  ).toEqual({ column: "identity", direction: IDENTITY_SORT_DEFAULTS.identity });
  expect(
    nextIdentitySort({ column: "identity", direction: "asc" }, "identity"),
  ).toEqual({ column: "identity", direction: "desc" });
});

import { expect, test } from "bun:test";

import {
  ROUTING_ACTIVITY_SOURCE_PROTOCOLS,
  activitySourceScopeParam,
} from "../src/lib/routingActivitySources";
import {
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
  hasOrganizationActivitySearchParams,
  replaceIdentityKindSelection,
  removeOrganizationActivitySearchParams,
  routingQueryFilters,
  withoutOrganizationActivityFilters,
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
      ["source_scope", "openai_responses"],
      ["source_scope", "anthropic_messages"],
    ]),
  );

  expect(filters.peopleOrKeys).toEqual(["person:usr_1", "key:oak_1"]);
  expect(filters.models).toEqual(["openai/gpt-5.5"]);
  expect(filters.sourceProtocols).toEqual([
    "openai_responses",
    "anthropic_messages",
  ]);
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
      sourceProtocols: [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS],
    },
    { startMs: 0, endMs: 60_000 },
  );

  expect(query.userIds).toEqual(["usr_1", "usr_2"]);
  expect(query.apiKeyIds).toEqual(["oak_1"]);
  expect(query.routerId).toBe("rtr_123");
  expect(query.status).toBe("completed");
});

test("ignores malformed identities at URL and query boundaries", () => {
  const parsed = activityFiltersFromSearchParams(
    new URLSearchParams([
      ["identity", "person:"],
      ["identity", "key:"],
      ["identity", "team:team_1"],
      ["identity", "person:usr_1"],
    ]),
  );
  expect(parsed.peopleOrKeys).toEqual(["person:usr_1"]);

  const query = routingQueryFilters(
    {
      ...parsed,
      peopleOrKeys: [
        "person:",
        "person:usr_1",
        "person:usr_1",
        "key:",
        "key:oak_1",
      ],
    },
    { startMs: 0, endMs: 60_000 },
  );
  expect(query.userIds).toEqual(["usr_1"]);
  expect(query.apiKeyIds).toEqual(["oak_1"]);
});

test("updates people and key selections independently", () => {
  const initial = ["person:usr_1", "key:oak_1"];
  const withDifferentPeople = replaceIdentityKindSelection(
    initial,
    "person",
    ["person:usr_2", "person:usr_3"],
  );

  expect(withDifferentPeople).toEqual([
    "person:usr_2",
    "person:usr_3",
    "key:oak_1",
  ]);
  expect(
    replaceIdentityKindSelection(withDifferentPeople, "key", ["key:oak_2"]),
  ).toEqual(["person:usr_2", "person:usr_3", "key:oak_2"]);
});

test("clears only one identity kind and normalizes replacement values", () => {
  const initial = ["person:usr_1", "key:oak_1", "future:value"];

  expect(replaceIdentityKindSelection(initial, "person", [])).toEqual([
    "key:oak_1",
    "future:value",
  ]);
  expect(
    replaceIdentityKindSelection(initial, "key", [
      " key:oak_2 ",
      "key:oak_2",
      "person:usr_2",
      "key:",
    ]),
  ).toEqual(["person:usr_1", "future:value", "key:oak_2"]);
});

test("clears organization-owned filters while preserving global filters", () => {
  const filters = withoutOrganizationActivityFilters({
    range: "1mo",
    rangeStart: null,
    rangeEnd: null,
    routerId: "rtr_previous_org",
    peopleOrKeys: ["person:usr_previous_org", "key:oak_previous_org"],
    models: ["openai/gpt-5.5"],
    provider: "openai",
    status: "completed",
    sourceProtocols: ["openai_responses"],
  });

  expect(filters).toEqual({
    range: "1mo",
    rangeStart: null,
    rangeEnd: null,
    routerId: "all",
    peopleOrKeys: [],
    models: ["openai/gpt-5.5"],
    provider: "openai",
    status: "completed",
    sourceProtocols: ["openai_responses"],
  });

  const params = new URLSearchParams([
    ["router", "rtr_previous_org"],
    ["identity", "person:usr_previous_org"],
    ["identity", "key:oak_previous_org"],
    ["model", "openai/gpt-5.5"],
    ["provider", "openai"],
    ["status", "completed"],
    ["range", "1mo"],
    ["page", "3"],
    ["focus_key", "oak_previous_org"],
    ["focus_person", "usr_previous_org"],
    ["focus_skill", "previous-org-skill"],
    ["q", "customer support"],
  ]);
  expect(hasOrganizationActivitySearchParams(params)).toBe(true);
  removeOrganizationActivitySearchParams(params);

  expect(hasOrganizationActivitySearchParams(params)).toBe(false);
  expect(params.get("router")).toBeNull();
  expect(params.getAll("identity")).toEqual([]);
  expect(params.get("page")).toBeNull();
  expect(params.get("focus_key")).toBeNull();
  expect(params.get("focus_person")).toBeNull();
  expect(params.get("focus_skill")).toBeNull();
  expect(params.getAll("model")).toEqual(["openai/gpt-5.5"]);
  expect(params.get("provider")).toBe("openai");
  expect(params.get("status")).toBe("completed");
  expect(params.get("range")).toBe("1mo");
  expect(params.get("q")).toBe("customer support");
});

test("normalizes source protocols and omits the all-protocol default", () => {
  const all = activityFiltersFromSearchParams(
    new URLSearchParams([
      ["source_scope", "unknown"],
      ["source_scope", ""],
    ]),
  );
  expect(all.sourceProtocols).toEqual(ROUTING_ACTIVITY_SOURCE_PROTOCOLS);
  expect(activityFilterSearchParams(all).getAll("source_scope")).toEqual([]);
  expect(activitySourceScopeParam(all.sourceProtocols)).toBe("all");

  const subset = activityFiltersFromSearchParams(
    new URLSearchParams([
      ["source_scope", "anthropic_messages"],
      ["source_scope", "openai_chat"],
      ["source_scope", "anthropic_messages"],
    ]),
  );
  expect(subset.sourceProtocols).toEqual([
    "openai_chat",
    "anthropic_messages",
  ]);
  expect(activityFilterSearchParams(subset).getAll("source_scope")).toEqual([
    "openai_chat",
    "anthropic_messages",
  ]);
  expect(activitySourceScopeParam(subset.sourceProtocols)).toBe(
    "openai_chat,anthropic_messages",
  );

  expect(
    activityFiltersFromSearchParams(
      new URLSearchParams({
        source_scope: "openai_responses,anthropic_messages",
      }),
    ).sourceProtocols,
  ).toEqual(["openai_responses", "anthropic_messages"]);
  expect(
    activityFiltersFromSearchParams(
      new URLSearchParams({ source_scope: "all" }),
    ).sourceProtocols,
  ).toEqual(ROUTING_ACTIVITY_SOURCE_PROTOCOLS);

  const none = activityFiltersFromSearchParams(
    new URLSearchParams({ source_scope: "none" }),
  );
  expect(none.sourceProtocols).toEqual([]);
  expect(activityFilterSearchParams(none).getAll("source_scope")).toEqual([
    "none",
  ]);
  expect(activitySourceScopeParam(none.sourceProtocols)).toBe("none");
});

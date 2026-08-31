import type {
  RoutingActivityQueryFilters,
  RoutingActivityStatus,
} from "../../lib/routingActivity";
import {
  ROUTING_ACTIVITY_SOURCE_PROTOCOLS,
  activitySourceProtocols,
} from "../../lib/routingActivitySources";
import type {
  DashboardFilters,
  DateRangePreset,
  TimeRange,
} from "./types";

const RANGE_PRESETS = new Set<DateRangePreset>([
  "15m",
  "30m",
  "1h",
  "3h",
  "1d",
  "2d",
  "1w",
  "1mo",
  "1y",
]);
const REQUEST_STATUSES = new Set([
  "completed",
  "provider_error",
  "selector_error",
  "aborted",
]);
const ACTIVITY_FILTER_PARAMS = [
  "range",
  "start",
  "end",
  "router",
  "identity",
  "model",
  "provider",
  "status",
  "source_scope",
] as const;

export const DEFAULT_FILTERS: DashboardFilters = {
  range: "1w",
  rangeStart: null,
  rangeEnd: null,
  routerId: "all",
  peopleOrKeys: [],
  models: [],
  provider: "all",
  status: "all",
  sourceProtocols: [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS],
};

export function activityFiltersFromSearchParams(
  params: URLSearchParams,
): DashboardFilters {
  const requestedRange = params.get("range");
  const range =
    requestedRange === "custom" ||
    RANGE_PRESETS.has(requestedRange as DateRangePreset)
      ? (requestedRange as DashboardFilters["range"])
      : DEFAULT_FILTERS.range;
  const rangeStart = validIsoDate(params.get("start"));
  const rangeEnd = validIsoDate(params.get("end"));
  const customRangeValid =
    range === "custom" &&
    rangeStart !== null &&
    rangeEnd !== null &&
    Date.parse(rangeStart) <= Date.parse(rangeEnd);
  const status = params.get("status");
  const sourceScopeValues = params.getAll("source_scope");
  const requestedSourceProtocols = activitySourceProtocols(sourceScopeValues);
  const explicitlySelectedNone = sourceScopeValues.some((value) =>
    value.split(",").some((part) => part.trim() === "none"),
  );
  const sourceProtocols = requestedSourceProtocols.length
    ? requestedSourceProtocols
    : explicitlySelectedNone
      ? []
      : [...ROUTING_ACTIVITY_SOURCE_PROTOCOLS];

  return {
    range: customRangeValid ? "custom" : range === "custom" ? "1w" : range,
    rangeStart: customRangeValid ? rangeStart : null,
    rangeEnd: customRangeValid ? rangeEnd : null,
    routerId: params.get("router") || DEFAULT_FILTERS.routerId,
    peopleOrKeys: uniqueNonEmpty(params.getAll("identity")).filter(
      isSupportedIdentity,
    ),
    models: uniqueNonEmpty(params.getAll("model")),
    provider: params.get("provider") || DEFAULT_FILTERS.provider,
    status:
      status && REQUEST_STATUSES.has(status) ? status : DEFAULT_FILTERS.status,
    sourceProtocols,
  };
}

export function activityFilterSearchParams(
  filters: DashboardFilters,
): URLSearchParams {
  const params = new URLSearchParams();
  replaceActivityFilterParams(params, filters);
  return params;
}

export function activityFilterSearchFromParams(params: URLSearchParams): string {
  return activityFilterSearchParams(
    activityFiltersFromSearchParams(params),
  ).toString();
}

export function routingQueryFilters(
  filters: DashboardFilters,
  timeRange: TimeRange,
): RoutingActivityQueryFilters {
  return {
    start: new Date(timeRange.startMs),
    end: new Date(timeRange.endMs),
    routerId: filters.routerId === "all" ? undefined : filters.routerId,
    apiKeyIds: identityIds(filters.peopleOrKeys, "key"),
    userIds: identityIds(filters.peopleOrKeys, "person"),
    models: filters.models,
    provider: filters.provider === "all" ? undefined : filters.provider,
    status:
      filters.status === "all"
        ? undefined
        : (filters.status as RoutingActivityStatus),
  };
}

export function replaceIdentityKindSelection(
  current: string[],
  kind: "person" | "key",
  next: string[],
): string[] {
  const otherKind = current.filter(
    (identity) => !identity.startsWith(`${kind}:`),
  );
  const nextForKind = uniqueNonEmpty(next).filter((identity) =>
    isIdentityOfKind(identity, kind),
  );
  return kind === "person"
    ? [...nextForKind, ...otherKind]
    : [...otherKind, ...nextForKind];
}

export function replaceActivityFilterParams(
  params: URLSearchParams,
  filters: DashboardFilters,
): void {
  const sourceProtocols = activitySourceProtocols(filters.sourceProtocols);
  for (const key of ACTIVITY_FILTER_PARAMS) params.delete(key);

  if (filters.range !== DEFAULT_FILTERS.range) {
    params.set("range", filters.range);
  }
  if (filters.range === "custom" && filters.rangeStart && filters.rangeEnd) {
    params.set("start", filters.rangeStart);
    params.set("end", filters.rangeEnd);
  }
  if (filters.routerId !== DEFAULT_FILTERS.routerId) {
    params.set("router", filters.routerId);
  }
  for (const identity of uniqueNonEmpty(filters.peopleOrKeys)) {
    params.append("identity", identity);
  }
  for (const model of uniqueNonEmpty(filters.models)) {
    params.append("model", model);
  }
  if (filters.provider !== DEFAULT_FILTERS.provider) {
    params.set("provider", filters.provider);
  }
  if (filters.status !== DEFAULT_FILTERS.status) {
    params.set("status", filters.status);
  }
  if (sourceProtocols.length === 0) {
    params.set("source_scope", "none");
  } else if (
    sourceProtocols.length !== ROUTING_ACTIVITY_SOURCE_PROTOCOLS.length
  ) {
    for (const protocol of sourceProtocols) {
      params.append("source_scope", protocol);
    }
  }
}

export function withoutOrganizationActivityFilters(
  filters: DashboardFilters,
): DashboardFilters {
  return {
    ...filters,
    routerId: DEFAULT_FILTERS.routerId,
    peopleOrKeys: [],
  };
}

export function removeOrganizationActivitySearchParams(
  params: URLSearchParams,
): void {
  params.delete("router");
  params.delete("identity");
  params.delete("page");
  params.delete("focus_key");
  params.delete("focus_person");
  params.delete("focus_skill");
}

export function hasOrganizationActivitySearchParams(
  params: URLSearchParams,
): boolean {
  return [
    "router",
    "identity",
    "page",
    "focus_key",
    "focus_person",
    "focus_skill",
  ].some((key) => params.has(key));
}

function uniqueNonEmpty(values: string[]): string[] {
  return Array.from(new Set(values.map((value) => value.trim()).filter(Boolean)));
}

function isSupportedIdentity(value: string): boolean {
  return isIdentityOfKind(value, "person") || isIdentityOfKind(value, "key");
}

function isIdentityOfKind(value: string, kind: "person" | "key"): boolean {
  const prefix = `${kind}:`;
  return value.startsWith(prefix) && value.slice(prefix.length).trim().length > 0;
}

function identityIds(values: string[], kind: "person" | "key"): string[] {
  const prefix = `${kind}:`;
  return uniqueNonEmpty(
    values
      .filter((identity) => identity.startsWith(prefix))
      .map((identity) => identity.slice(prefix.length)),
  );
}

function validIsoDate(value: string | null): string | null {
  return value && Number.isFinite(Date.parse(value)) ? value : null;
}

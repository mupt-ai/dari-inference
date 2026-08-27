import { activityFilterSearchParams } from "./activityFilterParams";
import type { DashboardFilters } from "./types";

export function peopleActivityPersonHref(
  personId: string,
  filters: DashboardFilters,
): string {
  return peopleActivityIdentityHref("person", personId, filters);
}

export function peopleActivityApiKeyHref(
  apiKeyId: string,
  filters: DashboardFilters,
): string {
  return peopleActivityIdentityHref("key", apiKeyId, filters);
}

function peopleActivityIdentityHref(
  kind: "person" | "key",
  id: string,
  filters: DashboardFilters,
): string {
  const params = activityFilterSearchParams({
    ...filters,
    peopleOrKeys: [`${kind}:${id}`],
  });
  params.set(kind === "person" ? "focus_person" : "focus_key", id);
  return `/activity/people?${params}`;
}

import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { KeyRound, UsersRound } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { cn, errorMessage } from "@/lib/utils";
import {
  getRoutingActivityPeopleKeys,
  getRoutingActivityPeopleSeries,
  type RoutingActivityPeopleKeys,
  type RoutingActivityPeopleSeries,
} from "@/lib/routingPeopleActivity";
import {
  ActivityErrorBanner,
  Panel,
} from "@/routes/observability/activityComponents";
import { ActivitySearchField } from "@/routes/observability/ActivitySearchField";
import { PeopleActivityCharts } from "@/routes/observability/PeopleActivityCharts";
import { PeopleKeysDetail } from "@/routes/observability/PeopleKeysDetail";
import {
  formatNumber,
  formatShortDate,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  buildIdentityRows,
  IDENTITY_SCOPE_OPTIONS,
  IDENTITY_SORT_DEFAULTS,
  nextIdentitySort,
  PEOPLE_KEYS_PAGE_SIZE,
  type IdentityScope,
  type IdentitySort,
  type IdentitySortColumn,
} from "@/routes/observability/peopleKeysRows";
import { SortableTableHeader } from "@/components/SortableTableHeader";
import type { MultiSelectOption } from "@/routes/observability/SearchableMultiSelect";
import {
  activityFilterSearchParams,
  routingQueryFilters,
  type TrackActivityRequest,
} from "@/routes/observability/activityFilterState";
import {
  activityFilterScopeKey,
  useScopedActivityResource,
} from "@/routes/observability/activityDataState";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";

export function PeopleKeysView({
  organizationId,
  filters,
  peopleOptions,
  timeRange,
  refreshVersion,
  trackActivityRequest,
}: {
  organizationId: string;
  filters: DashboardFilters;
  peopleOptions: MultiSelectOption[];
  timeRange: TimeRange;
  refreshVersion: number;
  trackActivityRequest: TrackActivityRequest;
}) {
  const sourceProtocols = filters.sourceProtocols;
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const focusedApiKeyId = searchParams.get("focus_key");
  const focusedPersonId = searchParams.get("focus_person");
  const [searchQuery, setSearchQuery] = useState("");
  const deferredSearchQuery = useDeferredValue(searchQuery);
  const [identityScope, setIdentityScope] = useState<IdentityScope>("all");
  const [sort, setSort] = useState<IdentitySort>({
    column: "lastActive",
    direction: "desc",
  });
  const [requestedPage, setRequestedPage] = useState(1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [comparisonPersonIds, setComparisonPersonIds] = useState<
    string[] | null
  >(null);
  const filterScopeKey = activityFilterScopeKey(organizationId, filters);
  const identityPageScopeKey = JSON.stringify([
    filterScopeKey,
    "identities",
    deferredSearchQuery,
    identityScope,
    sort.column,
    sort.direction,
    requestedPage,
  ]);
  const peopleSeriesScopeKey = JSON.stringify([
    filterScopeKey,
    "people-series",
    comparisonPersonIds,
  ]);
  const identityResource =
    useScopedActivityResource<RoutingActivityPeopleKeys>(
      "people-identities",
      identityPageScopeKey,
    );
  const peopleSeriesResource =
    useScopedActivityResource<RoutingActivityPeopleSeries>(
      "people-series",
      peopleSeriesScopeKey,
    );
  const identityPage = identityResource.data;
  const peopleSeries = peopleSeriesResource.data;
  const detailTriggerRef = useRef<HTMLButtonElement | null>(null);
  const openedIdentityRef = useRef<string | null>(null);

  useEffect(() => {
    setRequestedPage(1);
    setSelectedId(null);
    setDetailOpen(false);
    openedIdentityRef.current = null;
  }, [filterScopeKey]);

  useEffect(() => {
    const controller = new AbortController();
    const update = identityResource.begin();
    void trackActivityRequest(
      "people-identities",
      identityPageScopeKey,
      getRoutingActivityPeopleKeys(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          search: deferredSearchQuery,
          identityScope,
          sortBy: sort.column === "lastActive" ? "last_active" : sort.column,
          sortDirection: sort.direction,
          limit: PEOPLE_KEYS_PAGE_SIZE,
          offset: (requestedPage - 1) * PEOPLE_KEYS_PAGE_SIZE,
          sourceProtocols,
        },
        controller.signal,
      ),
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError")
          return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    identityPageScopeKey,
    identityResource.begin,
    refreshVersion,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  useEffect(() => {
    const controller = new AbortController();
    const update = peopleSeriesResource.begin();
    void trackActivityRequest(
      "people-series",
      peopleSeriesScopeKey,
      getRoutingActivityPeopleSeries(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          bucketSeconds: activityBucketSeconds(timeRange),
          comparisonUserIds: comparisonPersonIds ?? [],
          sourceProtocols,
        },
        controller.signal,
      ),
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError")
          return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    peopleSeriesScopeKey,
    peopleSeriesResource.begin,
    refreshVersion,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  const selectedPersonIds =
    comparisonPersonIds ??
    peopleSeries?.comparison_users.map((user) => user.id) ??
    [];

  const rows = useMemo(
    () => buildIdentityRows(identityPage?.identities ?? []),
    [identityPage?.identities],
  );
  const pageCount = Math.max(
    1,
    Math.ceil((identityPage?.identity_count ?? 0) / PEOPLE_KEYS_PAGE_SIZE),
  );
  const page = Math.min(requestedPage, pageCount);
  const selected = rows.find((row) => row.id === selectedId) ?? null;

  useEffect(() => {
    if (!identityPage || requestedPage <= pageCount) return;
    setRequestedPage(pageCount);
    setSelectedId(null);
    setDetailOpen(false);
  }, [identityPage, pageCount, requestedPage]);

  useEffect(() => {
    const focusId = focusedPersonId
      ? `person:${focusedPersonId}`
      : focusedApiKeyId
        ? `key:${focusedApiKeyId}`
        : null;
    if (!focusId || openedIdentityRef.current === focusId) return;
    const targetRow = focusedPersonId
      ? rows.find((row) => row.personId === focusedPersonId)
      : rows.find((row) =>
          row.apiKeys.some((key) => key.id === focusedApiKeyId),
        );
    if (!targetRow) return;

    setSearchQuery("");
    setIdentityScope("all");
    setRequestedPage(1);
    setSelectedId(targetRow.id);
    setDetailOpen(true);
    openedIdentityRef.current = focusId;
  }, [focusedApiKeyId, focusedPersonId, rows]);

  const handleSort = (column: IdentitySortColumn) => {
    setSort((current) => nextIdentitySort(current, column));
    setRequestedPage(1);
  };

  return (
    <div className="space-y-6">
      <Panel>
        {peopleSeriesResource.error && peopleSeries ? (
          <ActivityErrorBanner message={peopleSeriesResource.error} />
        ) : null}
        {peopleSeries ? (
          <PeopleActivityCharts
            activeSeries={peopleSeries.active_people_series}
            comparisonUsers={peopleSeries.comparison_users}
            series={peopleSeries.people_series}
            peopleOptions={peopleOptions}
            selectedPersonIds={selectedPersonIds}
            onSelectedPersonIdsChange={(userIds) =>
              setComparisonPersonIds(userIds.length ? userIds : null)
            }
            timeRange={timeRange}
          />
        ) : (
          <PeopleActivitySkeleton error={peopleSeriesResource.error} />
        )}
      </Panel>

      <Panel>
        <div className="flex flex-col gap-3 border-b border-border p-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex min-w-0 flex-1 flex-col gap-3 sm:flex-row sm:items-center">
            <ActivitySearchField
              id="people-keys-search"
              label="Search people and keys"
              value={searchQuery}
              onValueChange={(value) => {
                setSearchQuery(value);
                setRequestedPage(1);
                setSelectedId(null);
                setDetailOpen(false);
              }}
              placeholder="Search People & Keys…"
              controls="people-keys-table"
              className="sm:max-w-2xl"
            />
            <div
              className="inline-flex h-11 shrink-0 overflow-hidden rounded-md border border-input bg-muted/20 text-[13px]"
              role="group"
              aria-label="Show people or keys"
            >
              {IDENTITY_SCOPE_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={identityScope === option.value}
                  className={cn(
                    "h-full min-w-16 border-l border-border px-3 first:border-l-0 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
                    identityScope === option.value
                      ? "bg-foreground/15 text-foreground"
                      : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground",
                  )}
                  onClick={() => {
                    setIdentityScope(option.value);
                    setRequestedPage(1);
                    setSelectedId(null);
                    setDetailOpen(false);
                  }}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
          <p className="shrink-0 text-xs tabular-nums text-muted-foreground">
            {identityPage
              ? `Showing ${formatNumber(rows.length)} of ${formatNumber(identityPage.identity_count)}`
              : "Loading…"}
          </p>
        </div>

        {identityResource.error && identityPage ? (
          <ActivityErrorBanner message={identityResource.error} />
        ) : null}

        <table
          id="people-keys-table"
          className="w-full table-fixed text-left text-xs"
        >
          <caption className="sr-only">
            Activity grouped by assigned person or shared API key.
          </caption>
          <colgroup>
            <col className="w-[35%]" />
            <col className="hidden w-[7%] sm:table-column" />
            <col className="hidden w-[12%] md:table-column" />
            <col className="w-[12%]" />
            <col className="w-[12%]" />
            <col className="w-[10%]" />
            <col className="hidden w-[12%] lg:table-column" />
          </colgroup>
          <thead className="border-b border-border bg-muted/20 text-xs text-muted-foreground">
            <tr>
              <SortableTableHeader
                column="identity"
                label="Person / Key"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.identity}
                onSort={handleSort}
              />
              <SortableTableHeader
                column="keys"
                label="Keys"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.keys}
                className="hidden sm:table-cell"
                align="right"
                onSort={handleSort}
              />
              <SortableTableHeader
                column="conversations"
                label="Conversations"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.conversations}
                className="hidden md:table-cell"
                align="right"
                onSort={handleSort}
              />
              <SortableTableHeader
                column="messages"
                label="Messages Sent"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.messages}
                align="right"
                onSort={handleSort}
              />
              <SortableTableHeader
                column="tokens"
                label="Tokens"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.tokens}
                align="right"
                onSort={handleSort}
              />
              <SortableTableHeader
                column="spend"
                label="Spend"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.spend}
                align="right"
                onSort={handleSort}
              />
              <SortableTableHeader
                column="lastActive"
                label="Last Active"
                sort={sort}
                defaultDirection={IDENTITY_SORT_DEFAULTS.lastActive}
                className="hidden lg:table-cell"
                align="right"
                onSort={handleSort}
              />
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {identityResource.error && !identityPage ? (
              <tr>
                <td colSpan={7} className="px-4 py-10 text-center">
                  <p className="text-sm text-foreground">
                    People & Keys Could Not Be Loaded
                  </p>
                  <p className="mt-1 text-pretty text-xs text-muted-foreground">
                    {identityResource.error}
                  </p>
                </td>
              </tr>
            ) : !identityPage ? (
              <PeopleKeysTableSkeleton />
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-10 text-center">
                  <p className="text-sm text-foreground">
                    {identityPage.identity_count === 0 && !searchQuery
                      ? "No Activity in This Date Range"
                      : "No Matching Identities"}
                  </p>
                  <p className="mt-1 text-pretty text-xs text-muted-foreground">
                    {identityPage.identity_count === 0 && !searchQuery
                      ? "Choose a wider date range to include earlier activity."
                      : "Try a different search or identity type."}
                  </p>
                  {searchQuery || identityScope !== "all" ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-3 min-h-11"
                      onClick={() => {
                        setSearchQuery("");
                        setIdentityScope("all");
                        setRequestedPage(1);
                      }}
                    >
                      Show All Identities
                    </Button>
                  ) : null}
                </td>
              </tr>
            ) : (
              rows.map((row) => (
                <tr
                  key={row.id}
                  className={cn(
                    "group hover:bg-muted/10",
                    detailOpen && selected?.id === row.id && "bg-muted/30",
                  )}
                >
                  <th scope="row" className="min-w-0 px-3 py-3 font-normal">
                    <button
                      type="button"
                      onClick={(event) => {
                        detailTriggerRef.current = event.currentTarget;
                        setSelectedId(row.id);
                        setDetailOpen(true);
                      }}
                      aria-label={`View activity for ${row.name}`}
                      aria-haspopup="dialog"
                      aria-expanded={detailOpen && selected?.id === row.id}
                      className="flex min-h-11 w-full min-w-0 items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                    >
                      <span className="flex size-8 shrink-0 items-center justify-center rounded-md border border-border bg-muted/30 text-muted-foreground">
                        {row.personId ? (
                          <UsersRound className="size-3.5" aria-hidden="true" />
                        ) : (
                          <KeyRound className="size-3.5" aria-hidden="true" />
                        )}
                      </span>
                      <span className="min-w-0">
                        <span
                          className="block truncate text-foreground transition-colors group-hover:text-brand"
                          title={row.name}
                        >
                          {row.name}
                        </span>
                        <span
                          className="mt-0.5 block truncate text-xs text-muted-foreground transition-colors group-hover:text-brand"
                          title={row.secondary}
                        >
                          {row.secondary}
                        </span>
                        <span
                          className="mt-0.5 hidden truncate text-[11px] text-muted-foreground transition-colors group-hover:text-brand lg:block"
                          title={row.tertiary}
                        >
                          {row.tertiary}
                        </span>
                      </span>
                    </button>
                  </th>
                  <td className="hidden px-2 py-3 text-right tabular-nums sm:table-cell">
                    {row.apiKeys.length}
                  </td>
                  <td className="hidden px-2 py-3 text-right tabular-nums md:table-cell">
                    {row.conversations}
                  </td>
                  <td className="px-2 py-3 text-right tabular-nums">
                    {row.messages}
                  </td>
                  <td className="px-2 py-3 text-right tabular-nums">
                    {formatNumber(row.tokens)}
                  </td>
                  <td className="px-2 py-3 text-right tabular-nums">
                    {formatUsd(row.spend, true)}
                  </td>
                  <td className="hidden whitespace-nowrap px-3 py-3 text-right text-muted-foreground lg:table-cell">
                    {formatShortDate(row.lastActive)}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>

        {identityPage && rows.length > 0 && pageCount > 1 ? (
          <div className="flex justify-center border-t border-border px-3 py-2 text-xs text-muted-foreground">
            <nav
              aria-label="People and Keys Pagination"
              className="flex items-center gap-3"
            >
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-11"
                disabled={page === 1}
                onClick={() => {
                  setRequestedPage(page - 1);
                  setSelectedId(null);
                  setDetailOpen(false);
                }}
              >
                Previous
              </Button>
              <span className="whitespace-nowrap tabular-nums text-foreground">
                Page {page} of {pageCount}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-11"
                disabled={page === pageCount}
                onClick={() => {
                  setRequestedPage(page + 1);
                  setSelectedId(null);
                  setDetailOpen(false);
                }}
              >
                Next
              </Button>
            </nav>
          </div>
        ) : null}
      </Panel>

      <PeopleKeysDetail
        organizationId={organizationId}
        row={selected}
        timeRange={timeRange}
        sourceProtocols={sourceProtocols}
        focusedApiKeyId={focusedApiKeyId}
        open={detailOpen}
        onOpenChange={setDetailOpen}
        onOpenConversations={(apiKeyId) => {
          setDetailOpen(false);
          const params = activityFilterSearchParams({
            ...filters,
            peopleOrKeys: [`key:${apiKeyId}`],
            sourceProtocols,
          });
          navigate(`/activity/conversations?${params}`);
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          detailTriggerRef.current?.focus();
        }}
      />
    </div>
  );
}

function PeopleActivitySkeleton({ error }: { error: string | null }) {
  return (
    <div className="grid min-h-72 xl:grid-cols-2">
      {error ? (
        <div className="col-span-full flex min-h-72 items-center justify-center px-6 text-center text-xs text-muted-foreground">
          Activity charts are unavailable.
        </div>
      ) : (
        [0, 1].map((index) => (
          <div
            key={index}
            className="min-w-0 border-b border-border p-4 last:border-b-0 xl:border-b-0 xl:first:border-r"
          >
            <div className="h-4 w-36 animate-pulse bg-muted" />
            <div className="mt-3 h-56 animate-pulse bg-muted/40" />
          </div>
        ))
      )}
    </div>
  );
}

function PeopleKeysTableSkeleton() {
  return (
    <>
      {Array.from({ length: 4 }, (_, index) => (
        <tr key={index}>
          <td colSpan={7} className="px-3 py-3">
            <div className="h-11 animate-pulse bg-muted/40" />
          </td>
        </tr>
      ))}
    </>
  );
}

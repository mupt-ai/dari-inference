import { useEffect, useState } from "react";
import {
  CircleDollarSign,
  MessageSquareText,
  Repeat2,
  Workflow,
} from "lucide-react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getRoutingActivitySeries,
  type RoutingActivitySeries,
} from "@/lib/routingActivity";
import {
  getRoutingConversations,
  type RoutingConversationSort,
  type RoutingConversationSortColumn,
  type RoutingConversationSummary,
  type RoutingConversationsPage,
} from "@/lib/routingConversations";
import { activitySourceProtocolLabel } from "@/lib/routingActivitySources";
import { cn, errorMessage } from "@/lib/utils";
import { ActivityModelMixPanel } from "@/routes/observability/ActivityModelMixPanel";
import { ActivitySearchField } from "@/routes/observability/ActivitySearchField";
import {
  ActivityErrorBanner,
  EmptyState,
  MetricBand,
  Panel,
} from "@/routes/observability/activityComponents";
import {
  routingQueryFilters,
  type TrackActivityRequest,
} from "@/routes/observability/activityFilterState";
import {
  activityFilterScopeKey,
  useScopedActivityResource,
} from "@/routes/observability/activityDataState";
import { SortableTableHeader } from "@/routes/observability/SortableTableHeader";
import {
  formatNumber,
  formatShortDate,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";
import type { DashboardFilters, TimeRange } from "@/routes/observability/types";

const CONVERSATIONS_PAGE_SIZE = 20;
const SEARCH_SETTLE_MS = 250;
const DEFAULT_SORT: RoutingConversationSort = {
  column: "last_active",
  direction: "desc",
};
const DEFAULT_SORT_DIRECTIONS: Record<
  RoutingConversationSortColumn,
  RoutingConversationSort["direction"]
> = {
  last_active: "desc",
  messages: "desc",
  model_steps: "desc",
  model_switches: "desc",
  spend: "desc",
  tokens: "desc",
};

export function ConversationsView({
  organizationId,
  filters,
  timeRange,
  refreshVersion,
  trackActivityRequest,
}: {
  organizationId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
  refreshVersion: number;
  trackActivityRequest: TrackActivityRequest;
}) {
  const sourceProtocols = filters.sourceProtocols;
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const urlConversationQuery = searchParams.get("q") ?? "";
  const [conversationQuery, setConversationQuery] = useState(
    urlConversationQuery,
  );
  const [settledConversationQuery, setSettledConversationQuery] = useState(
    urlConversationQuery,
  );
  const sort = readSort(searchParams);
  const requestedPage = readPage(searchParams.get("page"));
  const filterScopeKey = activityFilterScopeKey(organizationId, filters);
  const activityScopeKey = JSON.stringify([filterScopeKey, "series"]);
  const pageScopeKey = JSON.stringify([
    filterScopeKey,
    "conversations",
    settledConversationQuery,
    sort.column,
    sort.direction,
    requestedPage,
  ]);
  const activityResource =
    useScopedActivityResource<RoutingActivitySeries>(activityScopeKey);
  const pageResource =
    useScopedActivityResource<RoutingConversationsPage>(pageScopeKey);
  const activity = activityResource.data;
  const page = pageResource.data;

  useEffect(() => {
    setConversationQuery(urlConversationQuery);
    setSettledConversationQuery(urlConversationQuery);
  }, [urlConversationQuery]);

  useEffect(() => {
    if (conversationQuery === settledConversationQuery) return;
    const timeout = window.setTimeout(() => {
      setSettledConversationQuery(conversationQuery);
      updateSearchParams(
        setSearchParams,
        { q: conversationQuery || null, page: null },
        true,
      );
    }, SEARCH_SETTLE_MS);
    return () => window.clearTimeout(timeout);
  }, [conversationQuery, setSearchParams, settledConversationQuery]);

  useEffect(() => {
    const controller = new AbortController();
    const update = activityResource.begin();
    void trackActivityRequest(
      "conversation-series",
      activityScopeKey,
      getRoutingActivitySeries(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          bucketSeconds: activityBucketSeconds(timeRange),
          sourceProtocols,
        },
        controller.signal,
      ),
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (isAbort(error)) return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    activityScopeKey,
    activityResource.begin,
    refreshVersion,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  useEffect(() => {
    const controller = new AbortController();
    const update = pageResource.begin();
    void trackActivityRequest(
      "conversation-page",
      pageScopeKey,
      getRoutingConversations(
        organizationId,
        {
          ...routingQueryFilters(filters, timeRange),
          sourceProtocols,
          search: settledConversationQuery.trim() || undefined,
          sort,
          limit: CONVERSATIONS_PAGE_SIZE,
          offset: (requestedPage - 1) * CONVERSATIONS_PAGE_SIZE,
        },
        controller.signal,
      ),
    )
      .then(update.succeed)
      .catch((error: unknown) => {
        if (isAbort(error)) return;
        update.fail(errorMessage(error));
      });
    return () => controller.abort();
  }, [
    pageScopeKey,
    pageResource.begin,
    refreshVersion,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
    trackActivityRequest,
  ]);

  useEffect(() => {
    if (!page) return;
    const availablePageCount = Math.max(
      1,
      Math.ceil(page.conversation_count / CONVERSATIONS_PAGE_SIZE),
    );
    if (requestedPage <= availablePageCount) return;
    updateSearchParams(
      setSearchParams,
      {
        page: availablePageCount === 1 ? null : String(availablePageCount),
      },
      true,
    );
  }, [page, requestedPage, setSearchParams]);

  const pageCount = Math.max(
    1,
    Math.ceil((page?.conversation_count ?? 0) / CONVERSATIONS_PAGE_SIZE),
  );

  const handleSort = (column: RoutingConversationSortColumn) => {
    const next = nextSort(sort, column);
    updateSearchParams(
      setSearchParams,
      {
        sort_by: next.column === DEFAULT_SORT.column ? null : next.column,
        sort_direction:
          next.column === DEFAULT_SORT.column &&
          next.direction === DEFAULT_SORT.direction
            ? null
            : next.direction,
        page: null,
      },
      false,
    );
  };

  return (
    <div className="space-y-5">
      <ConversationMetrics activity={activity} page={page} />

      {activityResource.error && !activity ? (
        <Panel>
          <div className="p-4">
            <EmptyState
              title="Agent Session Activity Could Not Be Loaded"
              description={activityResource.error}
            />
          </div>
        </Panel>
      ) : activity ? (
        <>
          {activityResource.error ? (
            <ActivityErrorBanner message={activityResource.error} />
          ) : null}
          <ActivityModelMixPanel
            series={activity.series}
            timeRange={timeRange}
            title="Activity Over Time"
          />
        </>
      ) : (
        <Panel className="p-4">
          <div className="h-[22rem] min-w-0">
            <Skeleton className="h-full w-full" />
          </div>
        </Panel>
      )}

      <Panel>
        <div className="flex flex-col gap-3 border-b border-border p-4 lg:flex-row lg:items-center lg:justify-between">
          <ActivitySearchField
            id="conversation-search"
            label="Search conversations"
            value={conversationQuery}
            onValueChange={setConversationQuery}
            placeholder="Search Agent Sessions…"
            controls="conversation-history-table"
            className="lg:max-w-2xl"
          />
          <p className="shrink-0 text-xs tabular-nums text-muted-foreground">
            {page
              ? `Showing ${formatNumber(page.conversations.length)} of ${formatNumber(page.conversation_count)}`
              : "Loading…"}
          </p>
        </div>

        {pageResource.error && page ? (
          <ActivityErrorBanner message={pageResource.error} />
        ) : null}

        <ConversationTable
          page={page}
          conversations={page?.conversations ?? []}
          sort={sort}
          error={page ? null : pageResource.error}
          onSort={handleSort}
          onOpen={(conversation) =>
            navigate(
              `/activity/conversations/${encodeURIComponent(conversation.conversation_ref)}`,
              { state: { returnTo: `${location.pathname}${location.search}` } }
            )
          }
        />

        {page && page.conversation_count > 0 && pageCount > 1 ? (
          <div className="flex justify-center border-t border-border px-3 py-2 text-xs text-muted-foreground">
            <nav
              aria-label="Agent Sessions Pagination"
              className="flex items-center gap-3"
            >
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-11"
                disabled={requestedPage === 1}
                onClick={() =>
                  updateSearchParams(
                    setSearchParams,
                    {
                      page:
                        requestedPage - 1 === 1
                          ? null
                          : String(requestedPage - 1),
                    },
                    false,
                  )
                }
              >
                Previous
              </Button>
              <span className="whitespace-nowrap tabular-nums text-foreground">
                Page {requestedPage} of {pageCount}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-11"
                disabled={requestedPage >= pageCount}
                onClick={() =>
                  updateSearchParams(
                    setSearchParams,
                    { page: String(requestedPage + 1) },
                    false,
                  )
                }
              >
                Next
              </Button>
            </nav>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}

function ConversationMetrics({
  activity,
  page,
}: {
  activity: RoutingActivitySeries | null;
  page: RoutingConversationsPage | null;
}) {
  return (
    <MetricBand
      metrics={[
        {
          label: "Messages Sent",
          value: activity ? (
            formatNumber(activity.summary.messages_sent)
          ) : (
            <Skeleton className="h-6 w-16" />
          ),
          detail: "User-Started Requests",
          icon: MessageSquareText,
        },
        {
          label: "Model Steps",
          value: activity ? (
            formatNumber(activity.summary.model_steps)
          ) : (
            <Skeleton className="h-6 w-16" />
          ),
          detail: "All Routed Inference Calls",
          icon: Workflow,
        },
        {
          label: "Model Switches",
          value: page ? (
            formatNumber(page.model_switches)
          ) : (
            <Skeleton className="h-6 w-16" />
          ),
          detail: page
            ? `${formatNumber(page.conversations_with_model_switches)} Agent Sessions With Switches`
            : "Agent Sessions With Route Changes",
          icon: Repeat2,
        },
        {
          label: "Provider Spend",
          value: activity ? (
            formatUsd(Number(activity.summary.provider_spend_usd ?? 0), true)
          ) : (
            <Skeleton className="h-6 w-20" />
          ),
          detail: "Selected Model Inference",
          icon: CircleDollarSign,
        },
      ]}
    />
  );
}

function ConversationTable({
  page,
  conversations,
  sort,
  error,
  onSort,
  onOpen,
}: {
  page: RoutingConversationsPage | null;
  conversations: RoutingConversationSummary[];
  sort: RoutingConversationSort;
  error: string | null;
  onSort: (column: RoutingConversationSortColumn) => void;
  onOpen: (conversation: RoutingConversationSummary) => void;
}) {
  return (
    <table
      id="conversation-history-table"
      className="w-full table-fixed text-left text-xs"
    >
      <caption className="sr-only">
        Routed conversations and their protocol-scoped model activity.
      </caption>
      <colgroup>
        <col className="w-[54%] md:w-[37%] xl:w-[31%]" />
        <col className="hidden w-[8%] md:table-column" />
        <col className="hidden w-[10%] lg:table-column" />
        <col className="hidden w-[11%] xl:table-column" />
        <col className="w-[12%]" />
        <col className="hidden w-[11%] sm:table-column" />
        <col className="hidden w-[16%] sm:table-column" />
      </colgroup>
      <thead className="border-b border-border bg-muted/20 text-[11px] text-muted-foreground">
        <tr>
          <th scope="col" className="px-4 py-3 font-normal">
            Agent Session
          </th>
          <SortableTableHeader
            column="messages"
            label="Messages"
            sort={sort}
            defaultDirection={DEFAULT_SORT_DIRECTIONS.messages}
            align="right"
            className="hidden md:table-cell"
            onSort={onSort}
          />
          <SortableTableHeader
            column="model_steps"
            label="Model Steps"
            sort={sort}
            defaultDirection={DEFAULT_SORT_DIRECTIONS.model_steps}
            align="right"
            className="hidden lg:table-cell"
            onSort={onSort}
          />
          <SortableTableHeader
            column="model_switches"
            label="Model Switches"
            sort={sort}
            defaultDirection={DEFAULT_SORT_DIRECTIONS.model_switches}
            align="right"
            className="hidden xl:table-cell"
            onSort={onSort}
          />
          <SortableTableHeader
            column="spend"
            label="Spend"
            sort={sort}
            defaultDirection={DEFAULT_SORT_DIRECTIONS.spend}
            align="right"
            onSort={onSort}
          />
          <SortableTableHeader
            column="tokens"
            label="Tokens"
            sort={sort}
            defaultDirection={DEFAULT_SORT_DIRECTIONS.tokens}
            align="right"
            className="hidden sm:table-cell"
            onSort={onSort}
          />
          <SortableTableHeader
            column="last_active"
            label="Last Active"
            sort={sort}
            defaultDirection={DEFAULT_SORT_DIRECTIONS.last_active}
            align="right"
            className="hidden sm:table-cell"
            onSort={onSort}
          />
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {error ? (
          <tr>
            <td colSpan={7} className="px-4 py-10 text-center">
              <p className="text-sm text-foreground">
                Agent Sessions Could Not Be Loaded
              </p>
              <p className="mt-1 text-pretty text-xs text-muted-foreground">
                {error}
              </p>
            </td>
          </tr>
        ) : page === null ? (
          <ConversationTableSkeleton />
        ) : conversations.length === 0 ? (
          <tr>
            <td colSpan={7} className="px-4 py-10 text-center">
              <p className="text-sm text-foreground">No Agent Sessions Found</p>
              <p className="mt-1 text-pretty text-xs text-muted-foreground">
                Try another page, identity, date range, or search term.
              </p>
            </td>
          </tr>
        ) : (
          conversations.map((conversation) => {
            const title = conversationTitle(conversation);
            const terminalStatus = terminalStatusLabel(
              conversation.terminal_status,
            );
            const owner =
              conversation.attributed_user_name ?? "Shared / Unassigned";
            const key = conversation.api_key_label;
            const router = conversation.router_name;
            const identityValues = [owner, key].filter(
              (value): value is string => Boolean(value),
            );
            return (
              <tr
                key={conversation.conversation_ref}
                className="group hover:bg-muted/10"
              >
                <th scope="row" className="min-w-0 px-4 py-2.5 font-normal">
                  <button
                    type="button"
                    onClick={() => onOpen(conversation)}
                    className="min-h-11 w-full min-w-0 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                    aria-label={`Open ${title}`}
                  >
                    <span
                      className="block truncate text-xs font-medium text-foreground transition-colors group-hover:text-brand"
                      title={title}
                    >
                      {title}
                    </span>
                    <span className="mt-1.5 flex min-w-0 items-center gap-x-2 overflow-hidden whitespace-nowrap text-[10px] text-muted-foreground transition-colors group-hover:text-brand">
                      {terminalStatus ? (
                        <span
                          className={cn(
                            "shrink-0 transition-colors group-hover:text-brand",
                            terminalStatus.tone,
                          )}
                        >
                          {terminalStatus.label}
                        </span>
                      ) : null}
                      {identityValues.map((value, index) => (
                        <span
                          key={`${index}:${value}`}
                          className="inline-flex min-w-0 max-w-56 items-center gap-2"
                          title={value}
                        >
                          {terminalStatus || index > 0 ? (
                            <span
                              className="h-3 w-px shrink-0 bg-border"
                              aria-hidden="true"
                            />
                          ) : null}
                          <span className="truncate transition-colors group-hover:text-brand">
                            {value}
                          </span>
                        </span>
                      ))}
                      <span className="inline-flex shrink-0 items-center gap-2 transition-colors group-hover:text-brand">
                        <span
                          className="h-3 w-px shrink-0 bg-border"
                          aria-hidden="true"
                        />
                        {activitySourceProtocolLabel(conversation.source_protocol)}
                      </span>
                      {conversation.context_runs > 1 ? (
                        <span className="inline-flex shrink-0 items-center gap-2 transition-colors group-hover:text-brand">
                          <span
                            className="h-3 w-px shrink-0 bg-border"
                            aria-hidden="true"
                          />
                          {`${formatNumber(conversation.context_runs)} Context Runs`}
                        </span>
                      ) : null}
                      {conversation.retention !== "retained" ? (
                        <span className="inline-flex shrink-0 items-center gap-2 transition-colors group-hover:text-brand">
                          <span
                            className="h-3 w-px shrink-0 bg-border"
                            aria-hidden="true"
                          />
                          {conversation.retention === "zdr"
                            ? "Zero Data Retention"
                            : "Mixed Retention"}
                        </span>
                      ) : null}
                    </span>
                    <span className="mt-1 flex min-w-0 items-center gap-2 overflow-hidden whitespace-nowrap text-[10px] text-muted-foreground transition-colors group-hover:text-brand">
                      {router ? (
                        <span className="max-w-64 truncate" title={router}>
                          {router}
                        </span>
                      ) : null}
                      <span className="md:hidden">
                        {conversation.messages_sent} Messages ·{" "}
                        {conversation.model_steps} Steps ·{" "}
                        {conversation.model_switches} Switches
                      </span>
                      <span className="sm:hidden">
                        {formatShortDate(conversation.last_at)}
                      </span>
                    </span>
                  </button>
                </th>
                <td className="hidden px-2 py-2.5 text-right tabular-nums md:table-cell">
                  {formatNumber(conversation.messages_sent)}
                </td>
                <td className="hidden px-2 py-2.5 text-right tabular-nums lg:table-cell">
                  {formatNumber(conversation.model_steps)}
                </td>
                <td className="hidden px-2 py-2.5 text-right tabular-nums xl:table-cell">
                  {formatNumber(conversation.model_switches)}
                </td>
                <td className="px-2 py-2.5 text-right tabular-nums">
                  {formatUsd(Number(conversation.provider_spend_usd ?? 0), true)}
                </td>
                <td className="hidden px-2 py-2.5 text-right tabular-nums sm:table-cell">
                  {formatNumber(conversation.provider_total_tokens)}
                </td>
                <td className="hidden whitespace-nowrap px-3 py-2.5 text-right text-[10px] text-muted-foreground sm:table-cell">
                  {formatShortDate(conversation.last_at)}
                </td>
              </tr>
            );
          })
        )}
      </tbody>
    </table>
  );
}

function ConversationTableSkeleton() {
  return (
    <>
      {Array.from({ length: 5 }, (_, index) => (
        <tr key={index}>
          <td colSpan={7} className="px-4 py-3">
            <Skeleton className="h-11 w-full" />
          </td>
        </tr>
      ))}
    </>
  );
}

function terminalStatusLabel(
  status: RoutingConversationSummary["terminal_status"],
): { label: string; tone: string } | null {
  if (status === "provider_error" || status === "selector_error") {
    return { label: "Erred", tone: "text-red-300" };
  }
  if (status === "aborted") {
    return { label: "Aborted", tone: "text-muted-foreground" };
  }
  return null;
}

function conversationTitle(conversation: RoutingConversationSummary): string {
  const identifier =
    conversation.agent_session_id ??
    conversation.conversation_id ??
    conversation.conversation_ref;
  return conversation.title ?? `Agent Session ${identifier}`;
}

function nextSort(
  current: RoutingConversationSort,
  column: RoutingConversationSortColumn,
): RoutingConversationSort {
  if (current.column !== column) {
    return { column, direction: DEFAULT_SORT_DIRECTIONS[column] };
  }
  return {
    column,
    direction: current.direction === "asc" ? "desc" : "asc",
  };
}

function readSort(params: URLSearchParams): RoutingConversationSort {
  const column = params.get("sort_by");
  const direction = params.get("sort_direction");
  const allowed: RoutingConversationSortColumn[] = [
    "last_active",
    "messages",
    "model_steps",
    "model_switches",
    "spend",
    "tokens",
  ];
  return {
    column: allowed.includes(column as RoutingConversationSortColumn)
      ? (column as RoutingConversationSortColumn)
      : DEFAULT_SORT.column,
    direction: direction === "asc" ? "asc" : "desc",
  };
}

function readPage(value: string | null): number {
  const parsed = Number.parseInt(value ?? "1", 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 1;
}

function updateSearchParams(
  setSearchParams: ReturnType<typeof useSearchParams>[1],
  updates: Record<string, string | null>,
  replace: boolean,
) {
  setSearchParams(
    (current) => {
      const next = new URLSearchParams(current);
      for (const [key, value] of Object.entries(updates)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      return next;
    },
    { replace }
  );
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

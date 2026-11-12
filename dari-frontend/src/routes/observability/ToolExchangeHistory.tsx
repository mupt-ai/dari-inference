import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";

import { HelpTooltip } from "@/components/EvalFormSections";
import { Skeleton } from "@/components/ui/skeleton";
import { activitySourceProtocolLabel } from "@/lib/routingActivitySources";
import {
  getRoutingToolExchanges,
  type RoutingToolExchange,
  type RoutingToolExchangeFilters,
} from "@/lib/routingToolExchanges";
import { cn, errorMessage } from "@/lib/utils";
import {
  routingQueryFilters,
  type TrackActivityRequest,
} from "@/routes/observability/activityFilterState";
import { formatShortDate } from "@/routes/observability/activityMetrics";
import type {
  DashboardFilters,
  TimeRange,
} from "@/routes/observability/types";

const TOOL_EXCHANGE_PAGE_SIZE = 5;

type CachedToolExchangePage = {
  items: RoutingToolExchange[];
  nextOffset: number | null;
};

export function ToolExchangeHistory({
  organizationId,
  capabilityId,
  filters,
  timeRange,
  refreshVersion,
  trackActivityRequest,
}: {
  organizationId: string;
  capabilityId: string;
  filters: DashboardFilters;
  timeRange: TimeRange;
  refreshVersion: number;
  trackActivityRequest: TrackActivityRequest;
}) {
  const [pages, setPages] = useState<CachedToolExchangePage[]>([]);
  const [pageIndex, setPageIndex] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingPage, setLoadingPage] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestVersion = useRef(0);
  const activeRequest = useRef<AbortController | null>(null);
  const pageIndexRef = useRef(0);
  const paginationQuery = useRef<RoutingToolExchangeFilters | null>(null);
  const visibleScope = JSON.stringify([
    organizationId,
    capabilityId,
    filters.routerId,
    filters.peopleOrKeys,
    filters.models,
    filters.provider,
    filters.status,
    filters.sourceProtocols,
    filters.range,
    filters.rangeStart,
    filters.rangeEnd,
  ]);
  const visibleScopeRef = useRef(visibleScope);
  const scopeKey = JSON.stringify([
    visibleScope,
    timeRange.startMs,
    timeRange.endMs,
    refreshVersion,
  ]);

  useEffect(() => {
    const scopeChanged = visibleScopeRef.current !== visibleScope;
    visibleScopeRef.current = visibleScope;
    if (!scopeChanged && pageIndexRef.current !== 0) return;

    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const version = ++requestVersion.current;
    const query = toolExchangeQuery(filters, timeRange, capabilityId, 0);
    paginationQuery.current = query;
    setLoading(scopeChanged || pages.length === 0);
    setLoadingPage(false);
    setError(null);
    if (scopeChanged) {
      pageIndexRef.current = 0;
      setPageIndex(0);
      setPages([]);
    }
    const request = getRoutingToolExchanges(
      organizationId,
      query,
      controller.signal,
    );
    void trackActivityRequest(
      "tool-exchange-history",
      scopeKey,
      request,
      { optional: true },
    )
      .then((page) => {
        if (version !== requestVersion.current) return;
        setPages([cachedPage(page.items, page.next_offset)]);
      })
      .catch((requestError: unknown) => {
        if (isAbort(requestError) || version !== requestVersion.current) return;
        setError(errorMessage(requestError));
      })
      .finally(() => {
        if (version === requestVersion.current) {
          setLoading(false);
          if (activeRequest.current === controller) activeRequest.current = null;
        }
      });
    return () => controller.abort();
  }, [scopeKey]);

  const showPreviousPage = () => {
    if (pageIndex === 0) return;
    activeRequest.current?.abort();
    activeRequest.current = null;
    requestVersion.current += 1;
    const previousIndex = pageIndex - 1;
    pageIndexRef.current = previousIndex;
    setPageIndex(previousIndex);
    setLoadingPage(false);
    setError(null);
  };

  const showNextPage = async () => {
    const nextIndex = pageIndex + 1;
    if (pages[nextIndex]) {
      activeRequest.current?.abort();
      activeRequest.current = null;
      requestVersion.current += 1;
      pageIndexRef.current = nextIndex;
      setPageIndex(nextIndex);
      setLoadingPage(false);
      setError(null);
      return;
    }

    const currentPage = pages[pageIndex];
    const query = paginationQuery.current;
    if (currentPage?.nextOffset === null || !query || loadingPage) return;

    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const version = ++requestVersion.current;
    setLoadingPage(true);
    setError(null);
    try {
      const page = await getRoutingToolExchanges(
        organizationId,
        { ...query, offset: currentPage.nextOffset },
        controller.signal,
      );
      if (version !== requestVersion.current) return;
      setPages((current) => [
        ...current,
        cachedPage(page.items, page.next_offset),
      ]);
      pageIndexRef.current = nextIndex;
      setPageIndex(nextIndex);
    } catch (requestError: unknown) {
      if (!isAbort(requestError) && version === requestVersion.current) {
        setError(errorMessage(requestError));
      }
    } finally {
      if (version === requestVersion.current) {
        setLoadingPage(false);
        if (activeRequest.current === controller) activeRequest.current = null;
      }
    }
  };

  const currentPage = pages[pageIndex];
  const items = currentPage?.items ?? [];
  const hasPreviousPage = pageIndex > 0;
  const hasNextPage = Boolean(pages[pageIndex + 1]) || (
    currentPage !== undefined && currentPage.nextOffset !== null
  );

  return (
    <section className="border-t border-border pt-5">
      <div>
        <h3 className="inline-flex items-center gap-1.5 text-xs font-medium">
          Recent Exchanges
          <HelpTooltip label="About Recent Exchanges">
            Calls and results in the selected date range.
          </HelpTooltip>
        </h3>
      </div>

      <div className="mt-3 min-h-[226px] divide-y divide-border border-y border-border">
        {loading ? (
          Array.from({ length: 3 }, (_, index) => (
            <div key={index} className="py-2">
              <Skeleton className="h-7 w-full" />
            </div>
          ))
        ) : items.length ? (
          items.map((exchange) => (
            <ToolExchangeRow key={toolExchangeKey(exchange)} exchange={exchange} />
          ))
        ) : (
          <p className="py-8 text-center text-xs text-muted-foreground">
            No exchanges match the current filters and date range.
          </p>
        )}
      </div>

      {error ? <p className="mt-2 text-xs text-destructive">{error}</p> : null}
      <nav
        aria-label="Recent exchange pages"
        className="mt-3 flex min-h-8 items-center justify-center gap-1"
      >
        <button
          type="button"
          onClick={showPreviousPage}
          disabled={!hasPreviousPage}
          aria-label="Show previous exchanges"
          title="Previous Exchanges"
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:text-muted-foreground/25"
        >
          <ChevronLeft className="size-4" aria-hidden="true" />
        </button>
        <button
          type="button"
          onClick={() => void showNextPage()}
          disabled={!hasNextPage || loadingPage}
          aria-label="Show next exchanges"
          title="Next Exchanges"
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:text-muted-foreground/25"
        >
          <ChevronRight className="size-4" aria-hidden="true" />
        </button>
      </nav>
    </section>
  );
}

function ToolExchangeRow({ exchange }: { exchange: RoutingToolExchange }) {
  const matched = exchange.state === "matched";
  const activityAt = matched
    ? exchange.result_observed_at
    : exchange.state === "unmatched_call"
      ? exchange.call_received_at
      : exchange.result_observed_at;
  const requestId =
    exchange.state === "orphan_result"
      ? exchange.result_request_id
      : exchange.call_request_id;
  const linkLabel =
    exchange.state === "orphan_result" ? "Open Tool Result" : "Open Tool Call";
  return (
    <div className="flex min-h-11 min-w-0 items-center gap-2 py-2">
      <span
        className={cn(
          "size-1.5 shrink-0",
          matched ? "bg-brand" : "bg-muted-foreground/50",
        )}
        aria-hidden="true"
      />
      <span className="shrink-0 text-xs text-foreground">
        {matched ? "Result Observed" : "No Result Observed"}
      </span>
      <div className="ml-auto flex min-w-0 items-center gap-1.5">
        <span className="min-w-0 truncate text-right text-[11px] text-muted-foreground">
          {activitySourceProtocolLabel(exchange.source_protocol)} ·{" "}
          {formatShortDate(activityAt)}
        </span>
        <ExchangeStepLink requestId={requestId} label={linkLabel} />
      </div>
    </div>
  );
}

function ExchangeStepLink({ requestId, label }: { requestId: string; label: string }) {
  return (
    <Link
      to={`/activity/conversations/${encodeURIComponent(requestId)}?step=${encodeURIComponent(requestId)}`}
      aria-label={label}
      title={label}
      className="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      <ExternalLink className="size-3" aria-hidden="true" />
    </Link>
  );
}

function toolExchangeKey(exchange: RoutingToolExchange): string {
  return exchange.state === "matched"
    ? `matched:${exchange.result_observation_id}`
    : exchange.state === "unmatched_call"
      ? `call:${exchange.call_event_id}`
      : `result:${exchange.result_observation_id}`;
}

function toolExchangeQuery(
  filters: DashboardFilters,
  timeRange: TimeRange,
  capabilityId: string,
  offset: number,
): RoutingToolExchangeFilters {
  return {
    ...routingQueryFilters(filters, timeRange),
    sourceProtocols: filters.sourceProtocols,
    states: ["matched", "unmatched_call"],
    capabilityId,
    includeTotal: false,
    limit: TOOL_EXCHANGE_PAGE_SIZE,
    offset,
  };
}

function cachedPage(
  items: RoutingToolExchange[],
  nextOffset: number | null,
): CachedToolExchangePage {
  return { items, nextOffset };
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

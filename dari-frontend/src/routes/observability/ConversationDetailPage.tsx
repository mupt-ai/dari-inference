import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  CircleDollarSign,
  MessageSquareText,
  Repeat2,
  Workflow,
} from "lucide-react";
import {
  useLocation,
  useNavigate,
  useOutletContext,
  useParams,
  useSearchParams,
} from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  CONVERSATION_DETAIL_FETCH_LIMIT,
  getRoutingConversation,
  type ConversationCommit,
  type AgentRequestClass,
  type RoutingConversationStream,
  type RoutingContextRunSummary,
  type RoutingConversationDetail,
  type RoutingConversationStep,
} from "@/lib/routingConversations";
import type { RoutingToolExchange } from "@/lib/routingToolExchanges";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { ConversationModelRoute } from "@/routes/observability/ConversationModelRoute";
import { ConversationContextRuns } from "@/routes/observability/ConversationContextRuns";
import { ConversationTimeline } from "@/routes/observability/ConversationTimeline";
import { canViewOrganizationActivity } from "@/lib/organizationRoles";
import { CommitList, PullRequestList } from "@/routes/observability/PullRequestLinks";
import { ConversationQueryList, SessionStreamPicker } from "./SessionStreamPicker";
import { EmptyState } from "@/routes/observability/activityComponents";
import { conversationHeaderContext } from "@/routes/observability/conversationHeaderContext";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";

type ReturnLocationState = { returnTo?: string } | null;

/** What one stream of the session has loaded so far. */
type StreamPage = {
  filteredSteps: number;
  contextRuns: RoutingContextRunSummary[];
  steps: RoutingConversationStep[];
  toolExchanges: RoutingToolExchange[];
  toolExchangesTruncated: boolean;
  hasMore: boolean;
  nextOffset: number | null;
};

function streamKey(requestClass: AgentRequestClass | undefined, agentId: string | undefined): string {
  return JSON.stringify([requestClass ?? null, agentId ?? null]);
}

export default function ConversationDetailPage() {
  const ctx = useOutletContext<AppContext>();
  const { conversationRef } = useParams<{ conversationRef: string }>();
  const [searchParams] = useSearchParams();
  const focusStepId = searchParams.get("step") ?? undefined;
  const focusToolCallId = searchParams.get("tool_call") ?? undefined;
  if (!conversationRef) return null;

  return (
    <ConversationDetailContent
      key={`${ctx.currentOrg.id}:${conversationRef}`}
      organizationId={ctx.currentOrg.id}
      conversationRef={conversationRef}
      focusStepId={focusStepId}
      focusToolCallId={focusToolCallId}
    />
  );
}

function ConversationDetailContent({
  organizationId,
  conversationRef,
  focusStepId,
  focusToolCallId,
}: {
  organizationId: string;
  conversationRef: string;
  focusStepId?: string;
  focusToolCallId?: string;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const [followFocus, setFollowFocus] = useState(true);
  const activeFocusStepId = followFocus ? focusStepId : undefined;
  const activeFocusToolCallId = followFocus ? focusToolCallId : undefined;
  const [conversation, setConversation] =
    useState<RoutingConversationDetail["conversation"] | null>(null);
  const [commits, setCommits] = useState<ConversationCommit[]>([]);
  const [streams, setStreams] = useState<RoutingConversationStream[]>([]);
  const [requestClass, setRequestClass] = useState<AgentRequestClass | undefined>();
  const [agentId, setAgentId] = useState<string | undefined>();
  // The shown stream's page; null while its first page loads. Every stream
  // opened so far keeps its page, so returning to one shows it at once, with
  // the older pages it had loaded, instead of loading it again.
  const [page, setPage] = useState<StreamPage | null>(null);
  const pagesRef = useRef(new Map<string, StreamPage>());
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);

  // Resolve a deep link inside its authorized session before loading pages.
  // Correlation navigation within the current stream must not reset pagination.
  const streamStateRef = useRef({ requestClass, agentId });
  streamStateRef.current = { requestClass, agentId };
  // Show a stream, with the page it already loaded if it has one, in one
  // render: the previous stream's steps never show under the new one.
  const showStream = useCallback((value: AgentRequestClass, id: string | undefined) => {
    // At once, not at the next render: a response that lands in between
    // must already see which stream is shown.
    streamStateRef.current = { requestClass: value, agentId: id };
    setRequestClass(value);
    setAgentId(id);
    setPage(pagesRef.current.get(streamKey(value, id)) ?? null);
  }, []);
  const isShown = useCallback((key: string) => {
    const current = streamStateRef.current;
    return streamKey(current.requestClass, current.agentId) === key;
  }, []);
  const [resolvedFocusStepId, setResolvedFocusStepId] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    setFollowFocus(true);
    setError(null);
    setResolvedFocusStepId(undefined);
    const current = streamStateRef.current;
    if (!focusStepId && current.requestClass !== undefined) return;
    void getRoutingConversation(organizationId, conversationRef, {
      limit: 1, signal: controller.signal, focusStepId,
    }).then((detail) => {
      if (controller.signal.aborted) return;
      const initial = detail.streams.find((stream) => stream.request_class === "main") ?? detail.streams[0];
      showStream(
        detail.focused_request_class ?? initial?.request_class ?? "unknown",
        focusStepId ? detail.focused_agent_id ?? undefined : initial?.agent_id ?? undefined,
      );
      setResolvedFocusStepId(focusStepId);
    }).catch((requestError: unknown) => {
      if (!controller.signal.aborted && !isAbort(requestError)) {
        setError(errorMessage(requestError));
      }
    });
    return () => controller.abort();
  }, [conversationRef, organizationId, focusStepId, showStream]);

  useEffect(() => {
    if (requestClass === undefined) return;
    const key = streamKey(requestClass, agentId);
    setLoadingMore(false);
    setError(null);
    setLoadMoreError(null);
    if (pagesRef.current.has(key)) return;
    const controller = new AbortController();
    void getRoutingConversation(organizationId, conversationRef, {
      limit: CONVERSATION_DETAIL_FETCH_LIMIT,
      offset: 0,
      signal: controller.signal,
      requestClass,
      agentId,
    })
      .then((detail) => {
        if (controller.signal.aborted) return;
        const loaded: StreamPage = {
          filteredSteps: detail.filtered_model_steps,
          contextRuns: detail.context_runs,
          steps: detail.steps,
          toolExchanges: detail.tool_exchanges,
          toolExchangesTruncated: detail.tool_exchanges_truncated,
          hasMore: detail.has_more,
          nextOffset: detail.next_offset,
        };
        pagesRef.current.set(key, loaded);
        setConversation(detail.conversation);
        setCommits(detail.commits);
        setStreams(detail.streams);
        // The stream may have been left before this effect was cleaned up:
        // its page is kept for the return, and the shown stream's stays.
        if (isShown(key)) setPage(loaded);
      })
      .catch((requestError: unknown) => {
        if (controller.signal.aborted || isAbort(requestError)) return;
        setError(errorMessage(requestError));
      });
    return () => controller.abort();
  }, [conversationRef, organizationId, requestClass, agentId, isShown]);

  const loadMore = useCallback(async () => {
    if (page === null || !page.hasMore || page.nextOffset === null || loadingMore) return;
    const key = streamKey(requestClass, agentId);
    // The stream may no longer be the shown one when its older page arrives:
    // the page still joins that stream's steps, and only the shown stream's
    // state changes.
    const shown = () => isShown(key);
    const offset = page.nextOffset;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const detail = await getRoutingConversation(organizationId, conversationRef, {
        limit: CONVERSATION_DETAIL_FETCH_LIMIT,
        offset,
        requestClass,
        agentId,
      });
      const current = pagesRef.current.get(key);
      // Leaving a stream and returning to it can ask for the same older page
      // twice; only the first answer for an offset joins the steps.
      if (current === undefined || current.nextOffset !== offset) return;
      // The returned page is chronological (oldest -> newest within the page)
      // and is strictly older than every already-loaded step, so it prepends.
      const merged: StreamPage = {
        filteredSteps: detail.filtered_model_steps,
        contextRuns: current.contextRuns,
        steps: [...detail.steps, ...current.steps],
        toolExchanges: mergeToolExchanges(detail.tool_exchanges, current.toolExchanges),
        toolExchangesTruncated: current.toolExchangesTruncated || detail.tool_exchanges_truncated,
        hasMore: detail.has_more,
        nextOffset: detail.next_offset,
      };
      pagesRef.current.set(key, merged);
      if (shown()) setPage(merged);
    } catch (requestError: unknown) {
      if (isAbort(requestError)) return;
      if (shown()) setLoadMoreError(errorMessage(requestError));
    } finally {
      if (shown()) setLoadingMore(false);
    }
  }, [conversationRef, isShown, loadingMore, organizationId, page, requestClass, agentId]);

  const loading = page === null;
  const hasMore = page?.hasMore ?? false;
  const steps = page?.steps ?? [];

  // If a deep link targets a step outside the initial page, walk older pages
  // until the step is loaded or the conversation is exhausted. Bounded by the
  // retained conversation length.
  const focusLoaded = Boolean(
    focusStepId && steps.some((step) => step.id === focusStepId),
  );
  useEffect(() => {
    if (
      !activeFocusStepId ||
      resolvedFocusStepId !== activeFocusStepId ||
      loading ||
      focusLoaded ||
      !hasMore ||
      loadingMore ||
      loadMoreError
    ) {
      return;
    }
    void loadMore();
  }, [
    activeFocusStepId,
    resolvedFocusStepId,
    focusLoaded,
    hasMore,
    loading,
    loadingMore,
    loadMore,
    loadMoreError,
  ]);

  const selectedStreams = streams.filter((stream) => stream.request_class === requestClass
    && (agentId === undefined || stream.agent_id === agentId));
  const routePath = selectedStreams.flatMap((stream) => stream.route_path);
  const background = requestClass === "auxiliary" || requestClass === "compaction" || requestClass === "side_reply";
  const changeStream = (value: AgentRequestClass, id?: string) => {
    setFollowFocus(false);
    showStream(value, id);
  };

  const state = location.state as ReturnLocationState;
  const returnTo = state?.returnTo ?? "/activity/conversations";
  const identifier =
    conversation?.agent_session_id ??
    conversation?.conversation_id ??
    conversation?.conversation_ref ??
    conversationRef;
  const title = conversation?.title ?? `Agent Session ${identifier}`;

  return (
    <div className="min-w-0 px-4 pt-5 pb-10 sm:px-6 sm:pt-6 sm:pb-10">
      <div className="mx-auto w-full max-w-[1120px]">
        <Button
          type="button"
          variant="ghost"
          onClick={() => navigate(returnTo)}
          className="-ml-2 h-8 gap-2 px-2 text-xs text-muted-foreground"
        >
          <ArrowLeft className="size-3.5" />
          Back To Agent Sessions
        </Button>

        {error ? (
          <div className="mt-5">
            <EmptyState
              title="Agent Session Could Not Be Loaded"
              description={error}
            />
          </div>
        ) : !conversation ? (
          <ConversationDetailSkeleton />
        ) : (
          <>
            <ConversationHeader
              conversation={conversation}
              commits={commits}
              title={title}
            />
            {conversation.retention === "zdr" ? null : (
              <SessionStreamPicker streams={streams} requestClass={requestClass ?? "unknown"}
                agentId={agentId} onChange={changeStream} />
            )}
            {conversation.retention === "zdr" ? null : page === null ? (
              <div className="mt-5" aria-label="Loading Steps">
                <Skeleton className="h-80 w-full" />
              </div>
            ) : background ? (
              <ConversationQueryList steps={steps} totalSteps={page.filteredSteps}
                hasMore={hasMore} loadingMore={loadingMore} loadMoreError={loadMoreError}
                onLoadMore={loadMore} focusStepId={activeFocusStepId} />
            ) : page.contextRuns.length > 1 ? (
              <ConversationContextRuns
                runs={page.contextRuns}
                steps={steps}
                toolExchanges={page.toolExchanges}
                toolExchangesTruncated={page.toolExchangesTruncated}
                hasMore={hasMore}
                loadingMore={loadingMore}
                loadMoreError={loadMoreError}
                onLoadMore={loadMore}
                focusStepId={activeFocusStepId}
                focusToolCallId={activeFocusToolCallId}
              />
            ) : (
              <>
                <ConversationModelRoute
                  steps={steps}
                  routePath={routePath}
                  totalModelSteps={page.filteredSteps}
                />
                <ConversationTimeline
                  steps={steps}
                  toolExchanges={page.toolExchanges}
                  toolExchangesTruncated={page.toolExchangesTruncated}
                  totalSteps={page.filteredSteps}
                  hasMore={hasMore}
                  loadingMore={loadingMore}
                  loadMoreError={loadMoreError}
                  onLoadMore={loadMore}
                  focusStepId={activeFocusStepId}
                  focusToolCallId={activeFocusToolCallId}
                />
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function mergeToolExchanges(
  older: RoutingToolExchange[],
  current: RoutingToolExchange[],
): RoutingToolExchange[] {
  const seen = new Set(current.map(toolExchangeKey));
  return [
    ...older.filter((exchange) => !seen.has(toolExchangeKey(exchange))),
    ...current,
  ];
}

function toolExchangeKey(exchange: RoutingToolExchange): string {
  return exchange.state === "matched"
    ? `matched:${exchange.result_observation_id}`
    : exchange.state === "unmatched_call"
      ? `call:${exchange.call_event_id}`
      : `result:${exchange.result_observation_id}`;
}

function ConversationHeader({
  conversation,
  commits,
  title,
}: {
  conversation: RoutingConversationDetail["conversation"];
  commits: ConversationCommit[];
  title: string;
}) {
  const { role } = useOutletContext<AppContext>().currentOrg;
  const metrics = [
    {
      label: "Messages",
      value: formatNumber(conversation.messages_sent),
      icon: MessageSquareText,
    },
    {
      label: "Model Steps",
      value: formatNumber(conversation.model_steps),
      icon: Workflow,
    },
    {
      label: "Model Switches",
      value: formatNumber(conversation.model_switches),
      icon: Repeat2,
    },
    {
      label: "Spend",
      value: formatUsd(Number(conversation.provider_spend_usd ?? 0), true),
      icon: CircleDollarSign,
    },
  ];

  return (
    <header className="mt-4 border-b border-border pb-5">
      <h1 className="text-balance text-base font-medium sm:text-lg">{title}</h1>
      <div className="mt-4 border border-border bg-border">
        <dl className="grid grid-cols-2 gap-px lg:grid-cols-5">
          {conversationHeaderContext(conversation).map((item) => (
            <div
              key={item.label}
              className="min-w-0 bg-card px-3 py-2.5 last:col-span-2 lg:last:col-span-1"
            >
              <dt className="text-xs text-faint">
                {item.label}
              </dt>
              <dd
                className="mt-1 truncate text-xs text-foreground"
                title={item.value}
              >
                {item.value}
              </dd>
            </div>
          ))}
        </dl>
        <dl className="grid grid-cols-2 gap-px border-t border-border sm:grid-cols-4">
          {metrics.map((metric) => {
            const Icon = metric.icon;
            return (
              <div key={metric.label} className="min-w-0 bg-card px-3 py-2.5">
                <dt className="flex min-w-0 items-center gap-1.5 text-[11px] text-muted-foreground">
                  <Icon
                    className="size-3 shrink-0 text-faint"
                    aria-hidden="true"
                  />
                  <span className="truncate">{metric.label}</span>
                </dt>
                <dd className="mt-1 text-sm font-medium tabular-nums text-foreground">
                  {metric.value}
                </dd>
              </div>
            );
          })}
        </dl>
        {conversation.pull_requests.length > 0 ? (
          <div className="flex min-w-0 items-start gap-3 border-t border-border bg-card px-3 py-2">
            <span className="w-24 shrink-0 text-xs leading-6 text-faint">Pull Requests</span>
            <PullRequestList
              pullRequests={conversation.pull_requests}
              showAllSessions={canViewOrganizationActivity(role)}
            />
          </div>
        ) : null}
        {commits.length > 0 ? (
          <div className="flex min-w-0 items-start gap-3 border-t border-border bg-card px-3 py-2">
            <span className="w-24 shrink-0 text-xs leading-6 text-faint">Commits</span>
            <CommitList commits={commits} />
          </div>
        ) : null}
      </div>
      {conversation.retention !== "retained" ? (
        <p className="mt-2 text-pretty text-xs text-muted-foreground">
          {conversation.retention === "zdr"
            ? "Zero Data Retention: only usage is recorded for this session."
            : "Some model steps do not have retained request or response content."}
        </p>
      ) : null}
    </header>
  );
}

function ConversationDetailSkeleton() {
  return (
    <div className="mt-5 space-y-5" aria-label="Loading Conversation">
      <Skeleton className="h-6 w-2/3" />
      <Skeleton className="h-16 w-full" />
      <Skeleton className="h-36 w-full" />
      <Skeleton className="h-80 w-full" />
    </div>
  );
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

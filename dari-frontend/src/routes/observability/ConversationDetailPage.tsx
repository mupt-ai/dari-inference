import { useEffect, useState } from "react";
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
  useParams, useSearchParams,
} from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getRoutingConversation,
  type RoutingConversationDetail,
} from "@/lib/routingConversations";
import { cn, errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { ConversationModelRoute } from "@/routes/observability/ConversationModelRoute";
import { ConversationTimeline } from "@/routes/observability/ConversationTimeline";
import { EmptyState } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatShortDate,
  formatUsd,
} from "@/routes/observability/activityMetrics";

type ReturnLocationState = { returnTo?: string } | null;

export default function ConversationDetailPage() {
  const ctx = useOutletContext<AppContext>();
  const { conversationRef } = useParams<{ conversationRef: string }>();
  const [searchParams] = useSearchParams();
  const focusStepId = searchParams.get("step") ?? undefined;
  if (!conversationRef) return null;

  return (
    <ConversationDetailContent
      key={`${ctx.currentOrg.id}:${conversationRef}`}
      organizationId={ctx.currentOrg.id}
      conversationRef={conversationRef}
      focusStepId={focusStepId}
    />
  );
}

function ConversationDetailContent({
  organizationId,
  conversationRef,
  focusStepId,
}: {
  organizationId: string;
  conversationRef: string;
  focusStepId?: string;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const [detail, setDetail] = useState<RoutingConversationDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    void getRoutingConversation(
      organizationId,
      conversationRef,
      controller.signal,
    )
      .then(setDetail)
      .catch((requestError: unknown) => {
        if (isAbort(requestError)) return;
        setError(errorMessage(requestError));
      });
    return () => controller.abort();
  }, [conversationRef, organizationId]);

  const state = location.state as ReturnLocationState;
  const returnTo = state?.returnTo ?? "/activity/conversations";
  const identifier =
    detail?.conversation.conversation_id ??
    detail?.conversation.conversation_ref ??
    conversationRef;
  const title = detail?.conversation.title ?? `Conversation ${identifier}`;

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
          Back To Conversations
        </Button>

        {error ? (
          <div className="mt-5">
            <EmptyState
              title="Conversation Could Not Be Loaded"
              description={error}
            />
          </div>
        ) : !detail ? (
          <ConversationDetailSkeleton />
        ) : (
          <>
            <ConversationHeader detail={detail} title={title} />
            <ConversationModelRoute steps={detail.steps} />
            <ConversationTimeline
              steps={detail.steps}
              truncated={detail.truncated}
              focusStepId={focusStepId}
            />
          </>
        )}
      </div>
    </div>
  );
}

function ConversationHeader({
  detail,
  title,
}: {
  detail: RoutingConversationDetail;
  title: string;
}) {
  const conversation = detail.conversation;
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
    <header className="mt-4 border-b border-border pb-4">
      <h1 className="text-balance text-base font-medium sm:text-lg">{title}</h1>
      <div className="mt-3 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
          {conversationHeaderContext(detail).map((item) => (
            <span
              key={item.label}
              className="min-w-0 max-w-80 truncate"
              title={`${item.label}: ${item.value}`}
            >
              <span className="text-foreground/60">{item.label}:</span>{" "}
              {item.value}
            </span>
          ))}
          <span className="whitespace-nowrap">
            <span className="text-foreground/60">Started:</span>{" "}
            {formatShortDate(conversation.first_at)}
          </span>
        </div>
        <dl className="grid shrink-0 grid-cols-2 border-y border-border sm:grid-cols-4 lg:border-y-0">
          {metrics.map((metric, index) => {
            const Icon = metric.icon;
            return (
              <div
                key={metric.label}
                className={cn(
                  "flex min-w-0 items-center justify-between gap-3 px-3 py-2",
                  index % 2 === 1 && "border-l border-border",
                  index >= 2 && "border-t border-border sm:border-t-0",
                  index > 0 && "sm:border-l sm:border-border",
                  index === 0 && "lg:pl-0",
                )}
              >
                <dt className="flex min-w-0 items-center gap-1.5 text-[10px] text-muted-foreground">
                  <Icon
                    className="size-3 shrink-0 text-brand"
                    aria-hidden="true"
                  />
                  <span className="truncate">{metric.label}</span>
                </dt>
                <dd className="shrink-0 text-xs font-medium tabular-nums text-foreground">
                  {metric.value}
                </dd>
              </div>
            );
          })}
        </dl>
      </div>
      {conversation.retention !== "retained" ? (
        <p className="mt-2 text-pretty text-xs text-muted-foreground">
          {conversation.retention === "zdr"
            ? "Request and response content was not retained under Zero Data Retention."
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

function conversationHeaderContext(
  detail: RoutingConversationDetail,
): Array<{ label: string; value: string }> {
  const conversation = detail.conversation;
  return [
    {
      label: "Owner",
      value: conversation.attributed_user_name ?? "Shared / Unassigned",
    },
    { label: "API Key", value: conversation.api_key_label },
    { label: "Router", value: conversation.router_name ?? "Deleted Router" },
  ].filter((item): item is { label: string; value: string } =>
    Boolean(item.value),
  );
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

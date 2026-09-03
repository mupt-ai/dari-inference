import { useEffect, useId, useRef, useState } from "react";
import { Bot, ChevronDown, UserRound } from "lucide-react";

import { apiFetchBlob } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  CONVERSATION_TIMELINE_DEFAULT_LIMIT,
  getRoutingConversationPayload,
  type RoutingConversationStep,
} from "@/lib/routingConversations";
import type { RoutingToolExchange } from "@/lib/routingToolExchanges";
import { activitySourceProtocolLabel } from "@/lib/routingActivitySources";
import { cn, errorMessage } from "@/lib/utils";
import { Panel } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import type { ConversationInput } from "@/routes/observability/conversationPayloads";
import {
  loadConversationStepPayloads,
  type ConversationStepPayloads,
} from "@/routes/observability/conversationStepPayloads";
import {
  ConversationSkillActivity,
  ConversationSkillSummary,
} from "@/routes/observability/ConversationSkillActivity";
import {
  ConversationContinuationGroup,
} from "@/routes/observability/ConversationContinuationGroup";
import { conversationStepRouteMetadata } from "@/routes/observability/conversationStepMetadata";
import { groupConversationTimelineSteps } from "@/routes/observability/conversationTimelineGrouping";
import {
  ConversationToolCalls,
  ConversationToolResults,
} from "@/routes/observability/ConversationToolExchanges";

export function ConversationTimeline({
  steps,
  toolExchanges,
  toolExchangesTruncated,
  totalSteps,
  hasMore,
  loadingMore,
  loadMoreError,
  onLoadMore,
  focusStepId,
  focusToolCallId,
  title = "Conversation Timeline",
}: {
  steps: RoutingConversationStep[];
  toolExchanges: RoutingToolExchange[];
  toolExchangesTruncated: boolean;
  totalSteps: number;
  hasMore: boolean;
  loadingMore: boolean;
  loadMoreError: string | null;
  onLoadMore: () => void;
  focusStepId?: string;
  focusToolCallId?: string;
  title?: string;
}) {
  // The API returns chronological pages and prepends older pages. Group in
  // chronological order first, then reverse the top-level timeline entries.
  const newestFirst = groupConversationTimelineSteps(
    steps,
    totalSteps,
  ).reverse();
  const [visibleEntryLimit, setVisibleEntryLimit] = useState(
    CONVERSATION_TIMELINE_DEFAULT_LIMIT,
  );
  const focusFound = Boolean(
    focusStepId && steps.some((step) => step.id === focusStepId),
  );
  const focused = focusFound ? focusStepId : undefined;
  const loadedCount = steps.length;
  const focusedEntryIndex = focused
    ? newestFirst.findIndex((entry) =>
        entry.kind === "step"
          ? entry.item.step.id === focused
          : entry.items.some(({ step }) => step.id === focused),
      )
    : -1;
  useEffect(() => {
    if (focusedEntryIndex < 0) return;
    setVisibleEntryLimit((current) =>
      Math.max(current, focusedEntryIndex + 1),
    );
  }, [focusedEntryIndex]);
  const visibleEntries = newestFirst.slice(0, visibleEntryLimit);
  const hasOlderRows = visibleEntryLimit < newestFirst.length || hasMore;
  const shownEntryCount = Math.min(visibleEntryLimit, newestFirst.length);
  const knownEntryCount = hasMore
    ? `${newestFirst.length}+`
    : String(newestFirst.length);

  const showOlderRows = () => {
    const loadedRowsRemaining = newestFirst.length - visibleEntryLimit;
    setVisibleEntryLimit(
      (current) => current + CONVERSATION_TIMELINE_DEFAULT_LIMIT,
    );
    if (
      hasMore &&
      loadedRowsRemaining < CONVERSATION_TIMELINE_DEFAULT_LIMIT
    ) {
      onLoadMore();
    }
  };
  return (
    <Panel className="mt-5">
      <div className="border-b border-border px-4 py-3 sm:px-5">
        <h2 className="text-sm font-medium">{title}</h2>
        <p className="mt-1 text-pretty text-xs text-muted-foreground">
          {`Showing ${shownEntryCount} of ${knownEntryCount} Timeline Rows · ${loadedCount} of ${totalSteps} Model Steps Loaded`}
        </p>
      </div>
      {focusStepId && !focusFound ? (
        <p className="border-b border-border bg-muted/20 px-5 py-2 text-xs text-muted-foreground">
          The linked request is outside the steps loaded so far.
          {hasMore && !loadMoreError
            ? " Loading older steps to reach it."
            : ""}
        </p>
      ) : null}
      {toolExchangesTruncated ? (
        <p className="border-b border-border bg-muted/20 px-5 py-2 text-xs text-muted-foreground">
          This page contains more than 200 tool exchanges. Correlation details
          are shown for the most recent 200.
        </p>
      ) : null}
      {visibleEntries.length === 0 ? (
        <p className="px-5 py-6 text-xs text-muted-foreground">
          No model steps are available for this conversation.
        </p>
      ) : (
        <ol className="divide-y divide-border">
          {visibleEntries.map((entry) => {
            if (entry.kind === "step") {
              const { step, index, previous } = entry.item;
              return (
                <ConversationStepRow
                  key={step.id}
                  step={step}
                  toolExchanges={toolExchangesForStep(toolExchanges, step.id)}
                  index={index}
                  previous={previous}
                  initiallyExpanded={
                    focused ? step.id === focused : index === totalSteps - 1
                  }
                  focused={step.id === focused}
                  focusToolCallId={
                    step.id === focused ? focusToolCallId : undefined
                  }
                />
              );
            }

            const focusedItem = entry.items.find(
              ({ step }) => step.id === focused,
            );
            return (
              <ConversationContinuationGroup
                key={`continuations:${entry.items.at(-1)?.step.id}`}
                items={entry.items}
                initiallyExpanded={focusedItem !== undefined}
                focusStepId={
                  focusedItem && !focusToolCallId
                    ? focusedItem.step.id
                    : undefined
                }
              >
                {[...entry.items].reverse().map(({ step, index, previous }) => (
                  <ConversationStepRow
                    key={step.id}
                    step={step}
                    toolExchanges={toolExchangesForStep(toolExchanges, step.id)}
                    index={index}
                    previous={previous}
                    initiallyExpanded={step.id === focused}
                    focused={step.id === focused}
                    focusToolCallId={
                      step.id === focused ? focusToolCallId : undefined
                    }
                    scrollFocusedIntoView={false}
                  />
                ))}
              </ConversationContinuationGroup>
            );
          })}
        </ol>
      )}
      {hasOlderRows ? (
        <div className="border-t border-border px-4 py-3 sm:px-5">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={showOlderRows}
            disabled={loadingMore}
            className="h-9 w-full gap-2 text-xs text-muted-foreground"
          >
            {loadingMore ? "Loading…" : "Show Older Rows"}
          </Button>
          {loadMoreError ? (
            <p className="mt-2 text-[11px] text-destructive">{loadMoreError}</p>
          ) : null}
        </div>
      ) : null}
    </Panel>
  );
}

function ConversationStepRow({
  step,
  toolExchanges,
  index,
  focused = false,
  previous,
  initiallyExpanded,
  focusToolCallId,
  scrollFocusedIntoView = true,
}: {
  step: RoutingConversationStep;
  toolExchanges: RoutingToolExchange[];
  index: number;
  focused?: boolean;
  previous?: RoutingConversationStep;
  initiallyExpanded: boolean;
  focusToolCallId?: string;
  scrollFocusedIntoView?: boolean;
}) {
  const [expanded, setExpanded] = useState(initiallyExpanded);
  const rowRef = useRef<HTMLLIElement | null>(null);
  useEffect(() => {
    if (!focused) return;
    setExpanded(true);
    if (scrollFocusedIntoView && !focusToolCallId) {
      rowRef.current?.scrollIntoView({ block: "center" });
    }
  }, [focused, focusToolCallId, scrollFocusedIntoView]);
  const [loaded, setLoaded] = useState(false);
  const [payloads, setPayloads] = useState<ConversationStepPayloads | null>(null);
  const [loading, setLoading] = useState(false);
  const switched = Boolean(
    previous?.selected_model &&
      step.selected_model &&
      previous.selected_model !== step.selected_model,
  );
  const contentId = `conversation-step-${step.id}`;
  const status = stepStatusLabel(step.status);
  const highlighted = useMomentaryHighlight(focused && !focusToolCallId);

  useEffect(() => {
    if (!expanded || loaded) return;
    const controller = new AbortController();
    let active = true;
    setLoading(true);
    void loadConversationStepPayloads({
      requestUrl: step.client_request_url,
      requestFormat: step.client_request_format,
      responseUrl: step.client_response_url,
      responseFormat: step.client_response_format,
      signal: controller.signal,
      loadPayload: getRoutingConversationPayload,
    })
      .then((nextPayloads) => {
        if (!active) return;
        setPayloads(nextPayloads);
        setLoaded(true);
      })
      .catch((requestError: unknown) => {
        if (!active || isAbort(requestError)) return;
        const message = errorMessage(requestError);
        setPayloads({
          request: { value: null, error: message },
          response: { value: null, error: message },
        });
        setLoaded(true);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [
    expanded,
    loaded,
    step.client_request_url,
    step.client_request_format,
    step.client_response_format,
    step.client_response_url,
  ]);

  return (
    <li
      id={`conversation-step-row-${step.id}`}
      ref={rowRef}
      className={cn(
        "transition-colors duration-150",
        highlighted && "bg-brand/10",
      )}
    >
      <button
        type="button"
        onClick={() => setExpanded((current) => !current)}
        aria-expanded={expanded}
        aria-controls={contentId}
        className="grid min-h-16 w-full grid-cols-[2rem_minmax(0,1fr)_auto] items-start gap-3 px-4 py-3 text-left hover:bg-muted/15 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring sm:px-5"
      >
        <span className="pt-0.5 text-[10px] tabular-nums text-muted-foreground">
          {String(index + 1).padStart(2, "0")}
        </span>
        <span className="min-w-0">
          <span className="flex min-h-5 flex-wrap items-center gap-2">
            <span
              className={cn(
                "text-xs font-medium",
                step.request_kind === "tool_continuation"
                  ? "text-muted-foreground"
                  : "text-foreground",
              )}
            >
              {requestKindLabel(step.request_kind)}
            </span>
            {status ? (
              <span className={cn("text-[10px]", status.tone)}>
                {status.label}
              </span>
            ) : null}
            {switched ? (
              <span className="inline-flex items-center border border-brand/40 px-1.5 py-0.5 text-[10px] text-brand">
                Model Switched
              </span>
            ) : null}
            {decisionSourceChip(step.decision_source)}
            {step.zdr ? (
              <span className="text-[10px] text-muted-foreground">
                Zero Data Retention
              </span>
            ) : null}
          </span>
          <span className="mt-1.5 block text-[10px] text-muted-foreground">
            {conversationStepRouteMetadata(step)}
          </span>
          {step.skill_events?.length ? (
            <span className="mt-2 block">
              <ConversationSkillSummary events={step.skill_events} />
            </span>
          ) : null}
        </span>
        <ChevronDown
          className={cn(
            "mt-0.5 size-4 text-muted-foreground transition-transform duration-150",
            expanded && "rotate-180",
          )}
          aria-hidden="true"
        />
      </button>

      {expanded ? (
        <div
          id={contentId}
          className="border-t border-border bg-background/30 px-4 py-4 sm:px-5"
        >
          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-4 w-28" />
              <Skeleton className="h-24 w-full" />
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-32 w-full" />
            </div>
          ) : (
            <div className="space-y-4">
              {payloads?.request.error ? (
                <PayloadLoadError
                  label="Request Content"
                  error={payloads.request.error}
                />
              ) : payloads?.request.value ? (
                <ConversationInputs
                  inputs={payloads.request.value}
                />
              ) : (
                <UnavailableContent
                  label="Request Content"
                  available={step.client_request_url !== null}
                  zdr={step.zdr}
                />
              )}

              {payloads?.request.value ? (
                <ConversationToolResults
                  inputs={payloads.request.value}
                  requestId={step.id}
                  toolExchanges={toolExchanges}
                  focusToolCallId={focusToolCallId}
                />
              ) : null}

              {payloads?.response.error ? (
                <PayloadLoadError
                  label="Model Response"
                  error={payloads.response.error}
                />
              ) : payloads?.response.value ? (
                <>
                  {payloads.response.value.text ? (
                    <TranscriptSurface
                      role="assistant"
                      label="Model Response"
                      text={payloads.response.value.text}
                    />
                  ) : payloads.response.value.toolCalls.length === 0 ? (
                    <TranscriptSurface
                      role="assistant"
                      label="Model Response"
                      text="No text response was stored for this step."
                    />
                  ) : null}
                  {payloads.response.value.toolCalls.length ? (
                    <ConversationToolCalls
                      calls={payloads.response.value.toolCalls}
                      requestId={step.id}
                      toolExchanges={toolExchanges}
                      focusToolCallId={focusToolCallId}
                    />
                  ) : null}
                </>
              ) : (
                <UnavailableContent
                  label="Model Response"
                  available={step.client_response_url !== null}
                  zdr={step.zdr}
                />
              )}

              <ConversationSkillActivity events={step.skill_events} />

              {step.error_message ? (
                <div className="border border-red-500/25 bg-red-500/5 p-3">
                  <div className="text-[10px] text-red-300">Error Detail</div>
                  <p className="mt-1.5 whitespace-pre-wrap break-words text-xs leading-5 text-foreground">
                    {step.error_message}
                  </p>
                </div>
              ) : null}

              <SelectorDecision step={step} />
              <StepMetadata step={step} />
            </div>
          )}
        </div>
      ) : null}
    </li>
  );
}

function ConversationInputs({ inputs }: { inputs: ConversationInput[] }) {
  return inputs
    .filter((input) => input.role !== "tool")
    .map((input, index) => (
      <TranscriptSurface
        key={`${input.toolCallId ?? input.role}:${index}`}
        role="input"
        label="Request Input"
        text={input.text || "No text content was stored for this input."}
      />
    ));
}

function TranscriptSurface({
  role,
  label,
  text,
}: {
  role: "input" | "assistant";
  label: string;
  text: string;
}) {
  const Icon = role === "assistant" ? Bot : UserRound;
  return (
    <section>
      <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
        <Icon
          className={cn("size-3.5", role === "assistant" && "text-brand")}
          aria-hidden="true"
        />
        <span>{label}</span>
      </div>
      <div
        className={cn(
          "mt-2 border-l-2 bg-muted/10",
          role === "assistant" ? "border-brand/50" : "border-border",
        )}
      >
        <ExpandableRawText text={text} />
      </div>
    </section>
  );
}

function ExpandableRawText({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  const long = text.length > 900 || text.split("\n").length > 12;

  return (
    <div>
      <div
        id={contentId}
        className={cn(
          "px-3 py-3",
          long && !expanded && "max-h-56 overflow-hidden",
        )}
      >
        <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-5 text-foreground">
          {text}
        </pre>
      </div>
      {long ? (
        <div className="border-t border-border px-3 py-2">
          <button
            type="button"
            onClick={() => setExpanded((current) => !current)}
            aria-expanded={expanded}
            aria-controls={contentId}
            className="inline-flex min-h-8 items-center gap-1.5 text-xs text-brand hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {expanded ? "Collapse Message" : "Show Full Message"}
            <ChevronDown
              className={cn(
                "size-3.5 transition-transform duration-150",
                expanded && "rotate-180",
              )}
              aria-hidden="true"
            />
          </button>
        </div>
      ) : null}
    </div>
  );
}

function useMomentaryHighlight(focused: boolean): boolean {
  const [highlighted, setHighlighted] = useState(false);
  useEffect(() => {
    if (!focused) {
      setHighlighted(false);
      return;
    }
    setHighlighted(true);
    const timeout = window.setTimeout(() => setHighlighted(false), 1_200);
    return () => window.clearTimeout(timeout);
  }, [focused]);
  return highlighted;
}

const DECISION_SOURCE_CHIPS: Record<string, { label: string; title: string }> = {
  selector: {
    label: "Decided",
    title: "The policy chose on this turn, on the critical path.",
  },
  speculative_selector: {
    label: "Decided",
    title:
      "The policy chose off the critical path while the predicted model already executed.",
  },
  lease_hold: {
    label: "Leased",
    title: "Served the committed lease pair; the policy was not consulted.",
  },
  prefetched_lease: {
    label: "Decided",
    title:
      "The policy chose two turns earlier, off the critical path; the stored decision applied here.",
  },
};

function decisionSourceChip(source: string | null) {
  const chip = source === null ? undefined : DECISION_SOURCE_CHIPS[source];
  if (!chip) return null;
  return (
    <span
      title={chip.title}
      className="inline-flex items-center border border-border px-1.5 py-0.5 text-[10px] text-muted-foreground"
    >
      {chip.label}
    </span>
  );
}

function SelectorDecision({ step }: { step: RoutingConversationStep }) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [content, setContent] = useState<string | null>(null);

  if (!step.selector_reason && !step.selector_output_url) return null;

  const toggle = async () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (content !== null || loading || !step.selector_output_url) return;
    setLoading(true);
    setError(null);
    try {
      const blob = await apiFetchBlob(step.selector_output_url);
      setContent(await blob.text());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  };

  const thinking = content === null ? null : selectorThinking(content);

  return (
    <div className="space-y-2">
      {step.selector_selected_model ? (
        <p className="text-[11px] text-muted-foreground">
          {selectorDecisionSummary(step)}
        </p>
      ) : null}
      {step.selector_output_url ? (
        <div>
          <button
            type="button"
            onClick={() => void toggle()}
            className="border border-border px-2 py-1 text-[10px] text-muted-foreground hover:bg-muted/15"
          >
            {open ? "Hide Selector Thinking" : "Show Selector Thinking"}
          </button>
          {open ? (
            error ? (
              <p className="mt-2 text-[11px] text-destructive">{error}</p>
            ) : loading || content === null ? (
              <p className="mt-2 text-[11px] text-muted-foreground">Loading…</p>
            ) : thinking ? (
              <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap border-l border-border bg-background/40 p-3 text-[11px] leading-5 text-muted-foreground">
                {thinking}
              </pre>
            ) : (
              <p className="mt-2 text-[11px] text-muted-foreground">
                No thinking was recorded for this decision.
              </p>
            )
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function selectorDecisionSummary(step: RoutingConversationStep): string {
  const model = step.selector_selected_model?.split("/").at(-1);
  if (!model) return "Selector unresolved.";
  const reasoning = step.selector_selected_reasoning_effort
    ? ` ${step.selector_selected_reasoning_effort}`
    : "";
  const turns = step.selector_lease_turns;
  const lease = turns === null
    ? ""
    : ` for ${turns} ${turns === 1 ? "turn" : "turns"}`;
  return `Selected ${model}${reasoning}${lease}`;
}

// Selector output is the policy's literal completion: an optional
// <think>...</think> trace followed by the action JSON. The trace itself may
// end with a stray closer the model wrote, so the split takes the last one.
function selectorThinking(text: string): string | null {
  const match = /^<think>([\s\S]*)<\/think>/.exec(text.trim());
  if (!match) return null;
  return match[1]!.replace(/<\/?think>/g, "").trim();
}

function StepMetadata({ step }: { step: RoutingConversationStep }) {
  const fields = [
    ["Input Tokens", nullableNumber(step.provider_input_tokens)],
    ["Cache-Read Tokens", nullableNumber(step.provider_cache_read_tokens)],
    ["Cache-Write Tokens", nullableNumber(step.provider_cache_write_tokens)],
    ["Output Tokens", nullableNumber(step.provider_output_tokens)],
    ["Provider Spend", formatUsd(Number(step.provider_spend_usd ?? 0), true)],
    ["Selector Latency", milliseconds(step.selector_latency_ms)],
    ["Provider Latency", milliseconds(step.provider_latency_ms)],
    ["Total Latency", milliseconds(step.total_latency_ms)],
    ["Source Protocol", activitySourceProtocolLabel(step.source_protocol)],
    ["Request ID", step.id],
  ];

  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-3 border-t border-border pt-4 sm:grid-cols-3">
      {fields.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-[10px] text-muted-foreground">{label}</dt>
          <dd
            className="mt-1 truncate text-[11px] tabular-nums text-foreground"
            title={value}
          >
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function UnavailableContent({
  label,
  available,
  zdr,
}: {
  label: string;
  available: boolean;
  zdr: boolean;
}) {
  return (
    <div className="border border-dashed border-border px-4 py-3">
      <div className="text-[10px] text-muted-foreground">{label}</div>
      <p className="mt-1 text-pretty text-xs leading-5 text-muted-foreground">
        {zdr
          ? "Content was not retained under Zero Data Retention."
          : available
            ? "Stored content could not be read."
            : "No stored content is available for this model step."}
      </p>
    </div>
  );
}

function PayloadLoadError({ label, error }: { label: string; error: string }) {
  return (
    <div className="border border-red-500/25 bg-red-500/5 px-4 py-3">
      <div className="text-[10px] text-red-300">{label}</div>
      <p className="mt-1 text-pretty text-xs leading-5 text-red-300">{error}</p>
    </div>
  );
}

function requestKindLabel(kind: string | null): string {
  if (kind === "user_message") return "User Message";
  if (kind === "tool_continuation") return "Tool Continuation";
  return "Routing Request";
}

function toolExchangesForStep(
  toolExchanges: RoutingToolExchange[],
  stepId: string,
): RoutingToolExchange[] {
  return toolExchanges.filter(
    (exchange) =>
      (exchange.state !== "orphan_result" &&
        exchange.call_request_id === stepId) ||
      (exchange.state !== "unmatched_call" &&
        exchange.result_request_id === stepId),
  );
}

function stepStatusLabel(
  status: RoutingConversationStep["status"],
): { label: string; tone: string } | null {
  if (status === "provider_error") {
    return { label: "Provider Error", tone: "text-red-300" };
  }
  if (status === "selector_error") {
    return { label: "Selector Error", tone: "text-red-300" };
  }
  if (status === "aborted") {
    return { label: "Aborted", tone: "text-muted-foreground" };
  }
  return null;
}

function nullableNumber(value: number | null): string {
  return value === null ? "Not Reported" : formatNumber(value);
}

function milliseconds(value: number | null): string {
  return value === null ? "Not Reported" : `${formatNumber(value)}ms`;
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

import { useEffect, useRef, type ReactNode } from "react";
import { ArrowUpRight, ChevronDown, Wrench } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import type { RoutingToolExchange } from "@/lib/routingToolExchanges";
import type {
  ConversationInput,
  ConversationOutput,
} from "@/routes/observability/conversationPayloads";

export function ConversationToolCalls({
  calls,
  requestId,
  toolExchanges,
  focusToolCallId,
}: {
  calls: ConversationOutput["toolCalls"];
  requestId: string;
  toolExchanges: RoutingToolExchange[];
  focusToolCallId?: string;
}) {
  return (
    <ToolExchangeGroup
      label="Tool Calls"
      focusedItemPresent={calls.some((call) => call.id === focusToolCallId)}
    >
      {calls.map((call, index) => {
        const resultRequestId = toolCallResultRequestId(
          call.id,
          requestId,
          toolExchanges,
        );
        return (
          <ToolExchangeRow
            key={call.id ?? `${call.name}-${index}`}
            label={`Call ${index + 1} - ${call.name}`}
            correlationId={call.id}
            focus={call.id !== null && call.id === focusToolCallId}
            link={
              resultRequestId && call.id
                ? {
                    requestId: resultRequestId,
                    toolCallId: call.id,
                    label: `Open Result For ${call.name}`,
                    title: "Jump To Tool Result",
                  }
                : null
            }
            text={
              call.arguments
                ? prettyJson(call.arguments)
                : "No arguments were stored."
            }
          />
        );
      })}
    </ToolExchangeGroup>
  );
}

export function ConversationToolResults({
  inputs,
  requestId,
  toolExchanges,
  focusToolCallId,
}: {
  inputs: ConversationInput[];
  requestId: string;
  toolExchanges: RoutingToolExchange[];
  focusToolCallId?: string;
}) {
  const results = inputs.filter((input) => input.role === "tool");
  if (results.length === 0) return null;

  return (
    <ToolExchangeGroup
      label="Tool Results"
      focusedItemPresent={results.some(
        (input) => input.toolCallId === focusToolCallId,
      )}
    >
      {results.map((input, index) => {
        const result = toolResultPresentation(
          input,
          requestId,
          toolExchanges,
        );
        return (
          <ToolExchangeRow
            key={`${input.toolCallId ?? input.role}:${index}`}
            label={`Result ${index + 1} - ${result.name}`}
            correlationId={input.toolCallId}
            focus={
              input.toolCallId !== null &&
              input.toolCallId === focusToolCallId
            }
            link={
              result.callRequestId && input.toolCallId
                ? {
                    requestId: result.callRequestId,
                    toolCallId: input.toolCallId,
                    label: `Open Call For ${result.name}`,
                    title: "Jump To Tool Call",
                  }
                : null
            }
            text={
              prettyJson(input.text) ||
              "No text content was stored for this input."
            }
          />
        );
      })}
    </ToolExchangeGroup>
  );
}

function ToolExchangeGroup({
  label,
  focusedItemPresent,
  children,
}: {
  label: string;
  focusedItemPresent: boolean;
  children: ReactNode;
}) {
  const detailsRef = useRef<HTMLDetailsElement | null>(null);
  useEffect(() => {
    if (focusedItemPresent && detailsRef.current) {
      detailsRef.current.open = true;
    }
  }, [focusedItemPresent]);

  return (
    <details ref={detailsRef} className="group/tool-exchanges">
      <summary className="flex min-h-7 cursor-pointer list-none items-center justify-between gap-3 pr-3 text-[10px] text-muted-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring">
        <span className="flex items-center gap-2">
          <Wrench className="size-3.5 text-brand" aria-hidden="true" />
          {label}
        </span>
        <ChevronDown
          className="size-3.5 text-muted-foreground transition-transform duration-150 group-open/tool-exchanges:rotate-180"
          aria-hidden="true"
        />
      </summary>
      <div className="mr-3 mt-2 divide-y divide-border/70 border-l-2 border-border pl-3">
        {children}
      </div>
    </details>
  );
}

type ToolFocusLink = {
  requestId: string;
  toolCallId: string;
  label: string;
  title: string;
};

function ToolExchangeRow({
  label,
  correlationId,
  focus,
  link,
  text,
}: {
  label: string;
  correlationId: string | null;
  focus: boolean;
  link: ToolFocusLink | null;
  text: string;
}) {
  const rowRef = useRef<HTMLDetailsElement | null>(null);
  const location = useLocation();
  useEffect(() => {
    if (!focus || !rowRef.current) return;
    return scheduleToolRowAlignment(
      rowRef.current,
      toolFocusPosition(location.state),
    );
  }, [focus, location.state]);

  return (
    <details ref={rowRef} className="group/tool-row">
      <summary className="peer -ml-3 -mr-3 flex min-h-6 cursor-pointer list-none items-center justify-between gap-3 px-3 py-1.5 text-[11px] text-foreground transition-colors duration-150 hover:bg-foreground/10 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
        <span className="flex min-w-0 items-center gap-2">
          <span className="truncate">{label}</span>
          {correlationId ? (
            link ? (
              <ToolCorrelationLink correlationId={correlationId} link={link} />
            ) : (
              <span
                className="truncate font-mono text-[10px] text-muted-foreground"
                title={`Correlation ID: ${correlationId}`}
              >
                [{correlationId}]
              </span>
            )
          ) : null}
        </span>
        <ChevronDown
          className="size-3 shrink-0 text-muted-foreground transition-transform duration-150 group-open/tool-row:rotate-180"
          aria-hidden="true"
        />
      </summary>
      <ToolCodeBlock text={text} />
    </details>
  );
}

function ToolCodeBlock({ text }: { text: string }) {
  return (
    <div className="-ml-3 -mr-3 px-3 pb-1.5 transition-colors duration-150 peer-hover:bg-foreground/5 peer-hover:[&>pre]:bg-transparent">
      <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words bg-background/40 p-2.5 font-mono text-[10px] leading-4 text-muted-foreground transition-colors duration-150">
        {text}
      </pre>
    </div>
  );
}

function toolCallResultRequestId(
  toolCallId: string | null,
  requestId: string,
  toolExchanges: RoutingToolExchange[],
): string | null {
  if (!toolCallId) return null;
  const exchange = toolExchanges.find(
    (candidate) =>
      candidate.state === "matched" &&
      candidate.call_request_id === requestId &&
      candidate.tool_call_id === toolCallId,
  );
  return exchange?.state === "matched" ? exchange.result_request_id : null;
}

function toolResultPresentation(
  input: ConversationInput,
  requestId: string,
  toolExchanges: RoutingToolExchange[],
): { name: string; callRequestId: string | null } {
  const exchange = toolExchanges.find(
    (candidate) =>
      candidate.state === "matched" &&
      candidate.result_request_id === requestId &&
      candidate.tool_call_id === input.toolCallId,
  );
  return {
    name: exchange?.state === "matched"
      ? exchange.observed_name
      : "Unknown Tool",
    callRequestId:
      exchange?.state === "matched" ? exchange.call_request_id : null,
  };
}

function ToolCorrelationLink({
  correlationId,
  link,
}: {
  correlationId: string;
  link: ToolFocusLink;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const search = toolFocusSearch(
    location.search,
    link.requestId,
    link.toolCallId,
  );
  return (
    <Link
      to={{ pathname: location.pathname, search, hash: location.hash }}
      onClick={(event) => {
        event.stopPropagation();
        if (
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey
        ) {
          return;
        }
        event.preventDefault();
        const bounds = event.currentTarget.getBoundingClientRect();
        const currentState = isLocationState(location.state)
          ? location.state
          : {};
        void navigate(
          { pathname: location.pathname, search, hash: location.hash },
          {
            state: {
              ...currentState,
              toolFocusViewportY: event.detail > 0 ? event.clientY : undefined,
              toolFocusAnchorOffsetY:
                event.detail > 0 ? event.clientY - bounds.top : undefined,
            },
          },
        );
      }}
      className="inline-flex min-w-0 translate-y-px items-center font-mono text-[10px] leading-4 text-muted-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      data-tool-correlation-link
      aria-label={link.label}
      title={link.title}
    >
      <span aria-hidden="true">[</span>
      <span className="truncate">{correlationId}</span>
      <ArrowUpRight className="ml-1 size-2.5 shrink-0" aria-hidden="true" />
      <span aria-hidden="true">]</span>
    </Link>
  );
}

function isLocationState(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

type ToolFocusPosition = {
  viewportY: number;
  anchorOffsetY: number;
};

function toolFocusPosition(state: unknown): ToolFocusPosition | undefined {
  if (!isLocationState(state)) return undefined;
  const viewportY = state.toolFocusViewportY;
  const anchorOffsetY = state.toolFocusAnchorOffsetY;
  if (
    typeof viewportY !== "number" ||
    !Number.isFinite(viewportY) ||
    typeof anchorOffsetY !== "number" ||
    !Number.isFinite(anchorOffsetY)
  ) {
    return undefined;
  }
  return { viewportY, anchorOffsetY };
}

function alignToolRowToViewport(
  row: HTMLDetailsElement,
  position: ToolFocusPosition | undefined,
): void {
  const header = row.querySelector(":scope > summary");
  if (!position || !(header instanceof HTMLElement)) {
    row.scrollIntoView({ block: "center" });
    return;
  }
  const anchor = header.querySelector("[data-tool-correlation-link]");
  const bounds = anchor instanceof HTMLElement
    ? anchor.getBoundingClientRect()
    : header.getBoundingClientRect();
  const anchorOffsetY = Math.min(
    Math.max(position.anchorOffsetY, 0),
    bounds.height,
  );
  const top = bounds.top + anchorOffsetY - position.viewportY;
  const scrollContainer = nearestVerticalScrollContainer(row);
  if (scrollContainer) {
    scrollContainer.scrollBy({ top });
  } else {
    window.scrollBy({ top });
  }
}

function nearestVerticalScrollContainer(element: HTMLElement): HTMLElement | null {
  let parent = element.parentElement;
  while (parent) {
    const overflowY = window.getComputedStyle(parent).overflowY;
    if (
      /^(auto|scroll|overlay)$/.test(overflowY) &&
      parent.scrollHeight > parent.clientHeight
    ) {
      return parent;
    }
    parent = parent.parentElement;
  }
  return null;
}

function scheduleToolRowAlignment(
  row: HTMLDetailsElement,
  position: ToolFocusPosition | undefined,
): () => void {
  let alignmentFrame: number | undefined;
  const disclosureFrame = window.requestAnimationFrame(() => {
    // Parent disclosures open in the same commit. Wait for final geometry.
    alignmentFrame = window.requestAnimationFrame(() => {
      alignToolRowToViewport(row, position);
    });
  });
  return () => {
    window.cancelAnimationFrame(disclosureFrame);
    if (alignmentFrame !== undefined) {
      window.cancelAnimationFrame(alignmentFrame);
    }
  };
}

function toolFocusSearch(
  currentSearch: string,
  requestId: string,
  toolCallId: string,
): string {
  const params = new URLSearchParams(currentSearch);
  params.set("step", requestId);
  params.set("tool_call", toolCallId);
  return `?${params.toString()}`;
}

function prettyJson(value: string): string {
  try {
    return JSON.stringify(JSON.parse(value), null, 2);
  } catch {
    return value;
  }
}

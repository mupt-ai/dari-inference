import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";
import type { IndexedConversationStep } from "@/routes/observability/conversationTimelineGrouping";
import { nearestVerticalScrollContainer } from "@/routes/observability/conversationScroll";

export function ConversationContinuationGroup({
  items,
  initiallyExpanded,
  focusStepId,
  children,
}: {
  items: IndexedConversationStep[];
  initiallyExpanded: boolean;
  focusStepId?: string;
  children: ReactNode;
}) {
  const [expanded, setExpanded] = useState(initiallyExpanded);
  const [hasExpanded, setHasExpanded] = useState(initiallyExpanded);
  const contentId = useId();
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const pendingAnchorRef = useRef<ViewportAnchor | null>(null);
  const scrolledFocusStepIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (!initiallyExpanded) return;
    setExpanded(true);
    setHasExpanded(true);
  }, [initiallyExpanded]);
  useLayoutEffect(() => {
    const anchor = pendingAnchorRef.current;
    const button = buttonRef.current;
    pendingAnchorRef.current = null;
    if (!anchor || !button) return;

    const restorePosition = () => {
      const delta = button.getBoundingClientRect().top - anchor.viewportTop;
      if (Math.abs(delta) < 0.5) return;
      if (anchor.scrollContainer) {
        anchor.scrollContainer.scrollTop += delta;
      } else {
        window.scrollBy(0, delta);
      }
    };

    restorePosition();
    const frame = window.requestAnimationFrame(restorePosition);
    return () => window.cancelAnimationFrame(frame);
  }, [expanded]);
  useLayoutEffect(() => {
    if (!focusStepId) {
      scrolledFocusStepIdRef.current = null;
      return;
    }
    if (!expanded || scrolledFocusStepIdRef.current === focusStepId) return;
    const focusedRow = document.getElementById(
      `conversation-step-row-${focusStepId}`,
    );
    if (!focusedRow) return;
    focusedRow.scrollIntoView({ block: "center" });
    scrolledFocusStepIdRef.current = focusStepId;
  }, [expanded, focusStepId]);

  if (items.length === 0) return null;
  const models = new Set(
    items.map(({ step }) => step.selected_model).filter(Boolean),
  ).size;
  const errors = items.filter(({ step }) => step.status !== "completed").length;
  const summary = continuationSummary(models, errors);

  return (
    <li>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => {
          const button = buttonRef.current;
          if (button) {
            pendingAnchorRef.current = {
              viewportTop: button.getBoundingClientRect().top,
              scrollContainer: nearestVerticalScrollContainer(button),
            };
          }
          const nextExpanded = !expanded;
          if (nextExpanded) setHasExpanded(true);
          setExpanded(nextExpanded);
        }}
        aria-expanded={expanded}
        aria-controls={contentId}
        aria-label={`${expanded ? "Collapse" : "Expand"} Tool Continuations, ${summary}`}
        className="grid min-h-12 w-full grid-cols-[2rem_minmax(0,1fr)] items-center gap-3 px-4 py-2.5 text-left hover:bg-muted/15 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring sm:px-5"
      >
        <span className="flex items-center text-muted-foreground" aria-hidden="true">
          <ChevronRight
            className={cn(
              "size-3.5 transition-transform duration-150",
              expanded && "rotate-90",
            )}
          />
        </span>
        <span className="min-w-0 text-[11px]">
          <span className="font-medium text-muted-foreground">
            {`Tool Continuations · ${summary}`}
          </span>
        </span>
      </button>

      {hasExpanded ? (
        <div
          id={contentId}
          hidden={!expanded}
          className="relative border-t border-border"
        >
          <span
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-px -left-[18px] -top-px w-2.5 sm:-left-5"
          >
            <span className="absolute left-0 top-0 h-3 w-full border-l border-t border-muted-foreground/50" />
            <span className="absolute bottom-0 left-0 h-3 w-full border-b border-l border-muted-foreground/50" />
          </span>
          <ol className="divide-y divide-border">
            {children}
          </ol>
        </div>
      ) : null}
    </li>
  );
}

type ViewportAnchor = {
  viewportTop: number;
  scrollContainer: HTMLElement | null;
};

function continuationSummary(models: number, errors: number): string {
  const parts = [`${models} ${models === 1 ? "Model" : "Models"} Used`];
  if (errors > 0) parts.push(`${errors} ${errors === 1 ? "Error" : "Errors"}`);
  return parts.join(" · ");
}

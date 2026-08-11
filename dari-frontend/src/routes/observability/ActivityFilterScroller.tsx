import {
  type ReactNode,
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  activityFilterScrollState,
  type ActivityFilterScrollState,
} from "@/routes/observability/activityFilterScrollState";

const MINIMUM_SCROLL_DISTANCE_PX = 160;

const INITIAL_SCROLL_STATE: ActivityFilterScrollState = {
  hasOverflow: false,
  canScrollLeft: false,
  canScrollRight: false,
};

export function ActivityFilterScroller({ children }: { children: ReactNode }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const [scrollState, setScrollState] =
    useState<ActivityFilterScrollState>(INITIAL_SCROLL_STATE);

  const updateScrollState = useCallback(() => {
    const container = containerRef.current;
    const scroller = scrollerRef.current;
    const content = contentRef.current;
    if (!container || !scroller || !content) return;

    const nextState = activityFilterScrollState({
      containerWidth: container.clientWidth,
      scrollerWidth: scroller.clientWidth,
      contentWidth: content.scrollWidth,
      scrollLeft: scroller.scrollLeft,
    });

    setScrollState((currentState) =>
      currentState.hasOverflow === nextState.hasOverflow &&
      currentState.canScrollLeft === nextState.canScrollLeft &&
      currentState.canScrollRight === nextState.canScrollRight
        ? currentState
        : nextState,
    );
  }, []);

  useLayoutEffect(() => {
    const container = containerRef.current;
    const scroller = scrollerRef.current;
    const content = contentRef.current;
    if (!container || !scroller || !content) return;

    updateScrollState();
    const resizeObserver = new ResizeObserver(updateScrollState);
    resizeObserver.observe(container);
    resizeObserver.observe(scroller);
    resizeObserver.observe(content);
    scroller.addEventListener("scroll", updateScrollState, { passive: true });

    return () => {
      resizeObserver.disconnect();
      scroller.removeEventListener("scroll", updateScrollState);
    };
  }, [updateScrollState]);

  const scrollFilters = (direction: -1 | 1) => {
    const scroller = scrollerRef.current;
    if (!scroller) return;

    const distance = Math.max(
      MINIMUM_SCROLL_DISTANCE_PX,
      scroller.clientWidth - MINIMUM_SCROLL_DISTANCE_PX,
    );
    scroller.scrollBy({ left: direction * distance, behavior: "auto" });
  };

  return (
    <div ref={containerRef} className="flex border-b border-border">
      <div
        ref={scrollerRef}
        className="min-w-0 flex-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        <div ref={contentRef} className="w-max min-w-full">
          {children}
        </div>
      </div>
      {scrollState.hasOverflow ? (
        <div
          className="flex shrink-0 items-stretch border-l border-border bg-background"
          role="group"
          aria-label="Activity Filter Navigation"
        >
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={!scrollState.canScrollLeft}
            onClick={() => scrollFilters(-1)}
            aria-label="Show Previous Activity Filters"
            title="Show Previous Activity Filters"
            className="h-auto w-11 p-0 text-muted-foreground hover:text-foreground disabled:opacity-25 sm:w-8"
          >
            <ChevronLeft className="size-3.5" aria-hidden="true" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={!scrollState.canScrollRight}
            onClick={() => scrollFilters(1)}
            aria-label="Show More Activity Filters"
            title="Show More Activity Filters"
            className="h-auto w-11 p-0 text-muted-foreground hover:text-foreground disabled:opacity-25 sm:w-8"
          >
            <ChevronRight className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}
    </div>
  );
}

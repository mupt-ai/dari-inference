import { HelpTooltip } from "@/components/EvalFormSections";
import type {
  RoutingContextRunSummary,
  RoutingConversationStep,
} from "@/lib/routingConversations";
import type { RoutingToolExchange } from "@/lib/routingToolExchanges";
import { ConversationModelRoute } from "@/routes/observability/ConversationModelRoute";
import { ConversationTimeline } from "@/routes/observability/ConversationTimeline";
import { formatNumber, formatShortDate } from "@/routes/observability/activityMetrics";

export function ConversationContextRuns({
  runs,
  steps,
  toolExchanges,
  toolExchangesTruncated,
  hasMore,
  loadingMore,
  loadMoreError,
  onLoadMore,
  focusStepId,
  focusToolCallId,
}: {
  runs: RoutingContextRunSummary[];
  steps: RoutingConversationStep[];
  toolExchanges: RoutingToolExchange[];
  toolExchangesTruncated: boolean;
  hasMore: boolean;
  loadingMore: boolean;
  loadMoreError: string | null;
  onLoadMore: () => void;
  focusStepId?: string;
  focusToolCallId?: string;
}) {
  const loadedByRun = new Map<string, RoutingConversationStep[]>();
  for (const step of steps) {
    const key = step.conversation_id ?? step.id;
    loadedByRun.set(key, [...(loadedByRun.get(key) ?? []), step]);
  }
  const visibleRuns = runs
    .filter((run) => loadedByRun.has(run.conversation_id ?? run.context_run_ref))
    .sort((a, b) => Date.parse(b.last_at) - Date.parse(a.last_at));

  return (
    <section className="mt-5 space-y-5" aria-labelledby="context-runs-heading">
      <div className="border-b border-border pb-3">
        <h2
          id="context-runs-heading"
          className="inline-flex items-center gap-1.5 text-sm font-medium"
        >
          Context Runs
          <HelpTooltip label="About Context Runs">
            Each context run has its own routing and lease lineage within this agent loop.
          </HelpTooltip>
        </h2>
      </div>
      {visibleRuns.map((run) => {
        const key = run.conversation_id ?? run.context_run_ref;
        const runSteps = loadedByRun.get(key) ?? [];
        const position =
          runs.findIndex(
            (candidate) => candidate.context_run_ref === run.context_run_ref,
          ) + 1;
        const firstLoadedRun =
          runs.find((candidate) =>
            loadedByRun.has(candidate.conversation_id ?? candidate.context_run_ref),
          )?.context_run_ref === run.context_run_ref;
        const focusedStepId = runSteps.some((step) => step.id === focusStepId)
          ? focusStepId
          : undefined;
        return (
          <div key={run.context_run_ref}>
            <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
              <div>
                <h3 className="text-xs font-medium">{`Context Run ${position}`}</h3>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {`${formatNumber(run.model_steps)} Model Steps · ${formatShortDate(run.first_at)}–${formatShortDate(run.last_at)}`}
                </p>
              </div>
              <code className="max-w-full truncate text-[11px] text-muted-foreground" title={key}>
                {key}
              </code>
            </div>
            <ConversationModelRoute
              steps={runSteps}
              routePath={run.route_path}
              totalModelSteps={run.model_steps}
              className="mb-4"
            />
            <ConversationTimeline
              steps={runSteps}
              toolExchanges={toolExchanges}
              toolExchangesTruncated={toolExchangesTruncated}
              totalSteps={run.model_steps}
              hasMore={firstLoadedRun && hasMore}
              loadingMore={firstLoadedRun && loadingMore}
              loadMoreError={firstLoadedRun ? loadMoreError : null}
              onLoadMore={onLoadMore}
              focusStepId={focusedStepId}
              focusToolCallId={focusedStepId ? focusToolCallId : undefined}
              title={`Context Run ${position} Timeline`}
            />
          </div>
        );
      })}
    </section>
  );
}

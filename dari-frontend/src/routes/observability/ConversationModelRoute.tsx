import { useId, useState } from "react";
import { ArrowRight, ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import { routeLabel, thinkingLevelLabel } from "@/lib/reasoning";
import type {
  RoutingConversationStep,
  RoutingRouteStep,
} from "@/lib/routingConversations";
import { cn } from "@/lib/utils";
import { Panel } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  modelRouteDescription,
  modelRouteTotals,
  type ModelRouteTotal,
} from "@/routes/observability/conversationModelRouteData";

export function ConversationModelRoute({
  steps,
  routePath,
  totalModelSteps,
  className = "mt-5",
}: {
  steps: RoutingConversationStep[];
  routePath: RoutingRouteStep[];
  totalModelSteps: number;
  className?: string;
}) {
  const totals = modelRouteTotals(steps);
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  const partialTotals = steps.length < totalModelSteps;

  return (
    <Panel className={className}>
      <div
        className={cn(
          "flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5",
          expanded && "border-b border-border",
        )}
      >
        <div className="min-w-0">
          <h2 className="text-sm font-medium">Model Route</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            {modelRouteDescription(routePath, totalModelSteps)}
          </p>
          {partialTotals ? (
            <p className="mt-1 text-[11px] text-muted-foreground">
              {`Usage totals reflect the ${steps.length} loaded ${steps.length === 1 ? "step" : "steps"}; the route shows the full context run.`}
            </p>
          ) : null}
        </div>
        {routePath.length > 0 ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="min-h-11 shrink-0 self-start justify-start gap-2 sm:justify-center"
            aria-expanded={expanded}
            aria-controls={contentId}
            onClick={() => setExpanded((current) => !current)}
          >
            {expanded ? "Hide Route" : "Show Route"}
            <ChevronDown
              className={cn(
                "size-3.5 transition-transform duration-150",
                expanded && "rotate-180",
              )}
              aria-hidden="true"
            />
          </Button>
        ) : null}
      </div>
      {expanded && routePath.length > 0 ? (
        <div id={contentId}>
          <div className="overflow-x-auto px-4 py-4 [scrollbar-width:none] sm:px-5 [&::-webkit-scrollbar]:hidden">
            <ol className="flex min-w-max items-center" aria-label="Model Route">
              {routePath.map((route, index) => (
                <li
                  key={`${index}-${route.model}-${route.thinking_level}`}
                  className="flex items-center"
                >
                  <span className="max-w-64 border-b border-brand/50 px-1 pb-1 text-xs text-foreground">
                    {routeLabel(route.model, route.thinking_level)}
                  </span>
                  {index < routePath.length - 1 ? (
                    <span className="flex w-9 shrink-0 items-center justify-center text-brand">
                      <ArrowRight className="size-3.5" aria-hidden="true" />
                    </span>
                  ) : null}
                </li>
              ))}
            </ol>
          </div>
          <ModelRouteTotals totals={totals} />
        </div>
      ) : null}
    </Panel>
  );
}

function ModelRouteTotals({ totals }: { totals: ModelRouteTotal[] }) {
  return (
    <table className="w-full table-fixed border-t border-border text-left text-[11px]">
      <caption className="sr-only">
        Usage totals for each model, thinking level, and provider in this
        context run.
      </caption>
      <colgroup>
        <col className="w-[58%] sm:w-[44%]" />
        <col className="w-[18%] sm:w-[12%]" />
        <col className="hidden w-[12%] sm:table-column" />
        <col className="hidden w-[16%] sm:table-column" />
        <col className="w-[24%] sm:w-[16%]" />
      </colgroup>
      <thead className="text-muted-foreground">
        <tr className="border-b border-border">
          <th scope="col" className="px-4 py-2 font-normal sm:px-5">
            Model
          </th>
          <th scope="col" className="px-2 py-2 text-right font-normal">
            Messages
          </th>
          <th
            scope="col"
            className="hidden px-2 py-2 text-right font-normal sm:table-cell"
          >
            Steps
          </th>
          <th
            scope="col"
            className="hidden px-2 py-2 text-right font-normal sm:table-cell"
          >
            Tokens
          </th>
          <th scope="col" className="px-4 py-2 text-right font-normal sm:px-5">
            Spend
          </th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {totals.map((total) => (
          <tr
            key={`${total.provider ?? "unresolved"}-${total.model}-${total.thinkingLevel}`}
          >
            <th
              scope="row"
              className="min-w-0 px-4 py-2.5 font-normal sm:px-5"
            >
              <span
                className="block truncate text-xs text-foreground"
                title={total.model}
              >
                {total.model}
              </span>
              <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                {total.thinkingLevel === null
                  ? (total.provider ?? "Selector Unresolved")
                  : `${thinkingLevelLabel(total.thinkingLevel)} · ${total.provider ?? "Selector Unresolved"}`}
              </span>
            </th>
            <td className="px-2 py-2.5 text-right tabular-nums">
              {total.messages}
            </td>
            <td className="hidden px-2 py-2.5 text-right tabular-nums sm:table-cell">
              {total.modelSteps}
            </td>
            <td className="hidden px-2 py-2.5 text-right tabular-nums sm:table-cell">
              {formatNumber(total.tokens)}
            </td>
            <td className="px-4 py-2.5 text-right tabular-nums text-foreground sm:px-5">
              {formatUsd(total.spend, true)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

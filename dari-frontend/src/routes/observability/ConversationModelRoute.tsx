import { useId, useState } from "react";
import { ArrowRight, ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { RoutingConversationStep } from "@/lib/routingConversations";
import { cn } from "@/lib/utils";
import { Panel } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatUsd,
} from "@/routes/observability/activityMetrics";

type ModelRouteSegment = {
  model: string;
  provider: string | null;
};

type ModelRouteTotal = {
  model: string;
  provider: string | null;
  messages: number;
  modelSteps: number;
  tokens: number;
  spend: number;
};

export function ConversationModelRoute({
  steps,
  totalModelSteps,
}: {
  steps: RoutingConversationStep[];
  totalModelSteps: number;
}) {
  const segments = modelRouteSegments(steps);
  const totals = modelRouteTotals(steps);
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  const partial = steps.length < totalModelSteps;

  return (
    <Panel className="mt-5">
      <div
        className={cn(
          "flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5",
          expanded && "border-b border-border",
        )}
      >
        <div className="min-w-0">
          <h2 className="text-sm font-medium">Model Route</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            {segments.length === 0
              ? "No downstream model was selected."
              : `${totals.length} ${totals.length === 1 ? "Model" : "Models"} Used · ${segments.length} ${segments.length === 1 ? "Route Segment" : "Route Segments"} · ${steps.length} ${steps.length === 1 ? "Model Step" : "Model Steps"}`}
          </p>
          {partial ? (
            <p className="mt-1 text-[10px] text-muted-foreground">
              {`Route reflects the ${steps.length} loaded ${steps.length === 1 ? "step" : "steps"}; load older steps to see the full conversation route.`}
            </p>
          ) : null}
        </div>
        {segments.length > 0 ? (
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
      {expanded && segments.length > 0 ? (
        <div id={contentId}>
          <div className="overflow-x-auto px-4 py-4 [scrollbar-width:none] sm:px-5 [&::-webkit-scrollbar]:hidden">
            <ol className="flex min-w-max items-center" aria-label="Model Route">
              {segments.map((segment, index) => (
                <li key={`${index}-${segment.model}`} className="flex items-center">
                  <span className="max-w-64 border-b border-brand/50 px-1 pb-1 text-xs text-foreground">
                    {segment.model}
                  </span>
                  {index < segments.length - 1 ? (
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
    <table className="w-full table-fixed border-t border-border text-left text-[10px]">
      <caption className="sr-only">
        Usage totals for each model in this conversation.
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
          <tr key={`${total.provider ?? "unresolved"}-${total.model}`}>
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
              <span className="mt-0.5 block truncate text-[9px] text-muted-foreground">
                {total.provider ?? "Selector Unresolved"}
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

function modelRouteSegments(
  steps: RoutingConversationStep[],
): ModelRouteSegment[] {
  const segments: ModelRouteSegment[] = [];
  for (const step of steps) {
    const model = step.selected_model ?? "Selector Unresolved";
    const previous = segments.at(-1);
    if (
      previous &&
      previous.model === model &&
      previous.provider === step.selected_provider
    ) {
      continue;
    }
    segments.push({ model, provider: step.selected_provider });
  }
  return segments;
}

function modelRouteTotals(steps: RoutingConversationStep[]): ModelRouteTotal[] {
  const totals = new Map<string, ModelRouteTotal>();
  for (const step of steps) {
    const model = step.selected_model ?? "Selector Unresolved";
    const provider = step.selected_provider;
    const key = `${provider ?? ""}\u0000${model}`;
    const total = totals.get(key) ?? {
      model,
      provider,
      messages: 0,
      modelSteps: 0,
      tokens: 0,
      spend: 0,
    };
    total.messages += step.request_kind === "user_message" ? 1 : 0;
    total.modelSteps += 1;
    total.tokens += step.provider_total_tokens ?? 0;
    total.spend += Number(step.provider_spend_usd ?? 0);
    totals.set(key, total);
  }
  return [...totals.values()];
}

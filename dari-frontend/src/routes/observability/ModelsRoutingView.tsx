import { useMemo, useState } from "react";
import {
  ArrowRight,
  ArrowRightLeft,
  Brain,
  GitBranch,
  Split,
} from "lucide-react";

import type {
  RoutingActivityModel,
  RoutingActivityModels,
  RoutingActivityModelTransition,
} from "@/lib/routingActivity";
import { Skeleton } from "@/components/ui/skeleton";
import {
  thinkingLevelLabel,
  type ReasoningEffort,
} from "@/lib/reasoning";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { ProviderAllocationPanel } from "@/routes/observability/ProviderAllocationPanel";
import { TransitionFlowChart } from "@/routes/observability/TransitionFlowChart";
import {
  EmptyState,
  MetricBand,
  Panel,
  SectionHeader,
} from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatPercent,
  formatProviderName,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import {
  OTHER_MODELS_COLOR,
  modelRouteKey,
  visibleModelColors,
} from "@/routes/observability/modelColors";
import {
  MODEL_SORT_DEFAULTS,
  TRANSITION_SORT_DEFAULTS,
  nextTableSort,
  sortModels,
  sortTransitions,
  type ModelSortColumn,
  type TransitionSortColumn,
} from "@/routes/observability/modelsRoutingTableData";
import {
  SortableTableHeader,
  type TableSort,
} from "@/components/SortableTableHeader";

const INITIAL_TRANSITION_ROWS = 10;
const ALL_PROVIDERS = "all";
const NO_PROVIDER = "__no_provider__";

export function ModelsRoutingView({
  activity,
  loading,
}: {
  activity: RoutingActivityModels | null;
  loading: boolean;
}) {
  const [showAllTransitions, setShowAllTransitions] = useState(false);
  const [providerFilter, setProviderFilter] = useState(ALL_PROVIDERS);
  const [modelSort, setModelSort] = useState<TableSort<ModelSortColumn>>({
    column: "steps",
    direction: "desc",
  });
  const [transitionSort, setTransitionSort] = useState<
    TableSort<TransitionSortColumn>
  >({ column: "occurrences", direction: "desc" });
  const colors = useMemo(
    () => visibleModelColors(activity ? colorRoutes(activity) : []),
    [activity],
  );
  const providerOptions = useMemo(() => {
    const providers = new Map<string, string>();
    for (const model of activity?.models ?? []) {
      providers.set(
        providerFilterValue(model.provider),
        formatProviderName(model.provider),
      );
    }
    return Array.from(providers, ([value, label]) => ({ value, label })).sort(
      (left, right) => left.label.localeCompare(right.label),
    );
  }, [activity]);

  if (!activity && loading) return <ModelsRoutingSkeleton />;
  if (!activity || activity.summary.model_steps === 0) {
    return (
      <EmptyState
        title="No Routing Activity"
        description="Choose a wider date range or clear filters to compare model routing."
      />
    );
  }

  const { summary } = activity;
  const activeProviderFilter =
    providerFilter === ALL_PROVIDERS ||
    providerOptions.some((option) => option.value === providerFilter)
      ? providerFilter
      : ALL_PROVIDERS;
  const modelRows = sortModels(
    activity.models.filter(
      (model) =>
        activeProviderFilter === ALL_PROVIDERS ||
        providerFilterValue(model.provider) === activeProviderFilter,
    ),
    modelSort,
  );
  const sortedTransitions = sortTransitions(
    activity.transitions,
    transitionSort,
  );
  const transitionRows = showAllTransitions
    ? sortedTransitions
    : sortedTransitions.slice(0, INITIAL_TRANSITION_ROWS);
  const totalSwitches =
    summary.model_switches + summary.thinking_level_switches;
  return (
    <div className="space-y-6">
      <MetricBand
        metrics={[
          {
            label: "Observed Model Switches",
            value: formatNumber(summary.model_switches),
            detail: "Adjacent Model or Provider Changes",
            icon: GitBranch,
          },
          {
            label: "Thinking Level Switches",
            value: formatNumber(summary.thinking_level_switches),
            detail: "Same Model, Changed Thinking Level",
            icon: Brain,
          },
          {
            label: "Conversations With Switches",
            value: formatPercent(summary.switched_conversation_rate),
            detail: `${formatNumber(summary.switched_conversations)} of ${formatNumber(summary.observed_conversations)} Observed Conversations`,
            icon: Split,
          },
          {
            label: "Cross-Provider Switches",
            value: formatPercent(summary.cross_provider_switch_rate),
            detail: `${formatNumber(summary.cross_provider_switches)} of ${formatNumber(summary.model_switches)} Observed Switches`,
            icon: ArrowRightLeft,
          },
        ]}
      />

      <ProviderAllocationPanel models={activity.models} colors={colors} />

      <Panel>
        <div className="border-b border-border p-4">
          <SectionHeader
            title="Model Performance"
            description="Volume, spend, estimated savings vs the most expensive enabled model, provider latency, and completion status for each selected model, thinking level, and provider route."
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1040px] text-left text-xs">
            <caption className="sr-only">
              Model and thinking level activity, spend, savings, latency, and non-completion rate
            </caption>
            <thead className="border-b border-border bg-muted/20 text-xs text-muted-foreground">
              <tr>
                <SortableTableHeader
                  column="model"
                  label="Model"
                  sort={modelSort}
                  defaultDirection={MODEL_SORT_DEFAULTS.model}
                  onSort={(column) =>
                    setModelSort((current) =>
                      nextTableSort(current, column, MODEL_SORT_DEFAULTS),
                    )
                  }
                />
                <th scope="col" className="px-4 py-2 font-normal">
                  Thinking Level
                </th>
                <th scope="col" className="px-2 py-1 font-normal">
                  <DropdownSelect
                    value={activeProviderFilter}
                    onValueChange={setProviderFilter}
                    options={[
                      { value: ALL_PROVIDERS, label: "All Providers" },
                      ...providerOptions,
                    ]}
                    ariaLabel="Filter Model Performance by provider"
                    className="h-8 w-full border-0 px-2 text-xs font-normal text-muted-foreground hover:bg-muted"
                    contentClassName="min-w-40"
                    selectedOptionStyle="accent"
                  />
                </th>
                {(
                  [
                    ["steps", "Model Steps"],
                    ["tokens", "Tokens"],
                    ["spend", "Provider Spend"],
                    ["costPerStep", "Cost / Step"],
                    ["savings", "Estimated Savings"],
                    ["latency", "Latency P95"],
                    ["nonCompletion", "Non-Completion"],
                  ] as const
                ).map(([column, label]) => (
                  <SortableTableHeader
                    key={column}
                    column={column}
                    label={label}
                    sort={modelSort}
                    defaultDirection={MODEL_SORT_DEFAULTS[column]}
                    align="right"
                    onSort={(selectedColumn) =>
                      setModelSort((current) =>
                        nextTableSort(
                          current,
                          selectedColumn,
                          MODEL_SORT_DEFAULTS,
                        ),
                      )
                    }
                  />
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {modelRows.map((model) => (
                <ModelPerformanceRow
                  key={modelRouteKey(
                    model.model,
                    model.thinking_level,
                    model.provider,
                  )}
                  model={model}
                  color={
                    colors.get(
                      modelRouteKey(
                        model.model,
                        model.thinking_level,
                        model.provider,
                      ),
                    ) ??
                    (model.model === "selector-unresolved"
                      ? "var(--chart-red)"
                      : OTHER_MODELS_COLOR)
                  }
                />
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <Panel>
        <div className="border-b border-border p-4">
          <SectionHeader
            title="Observed Model Transitions"
            description="Adjacent selected routes within the same observed conversation, including thinking level changes on the same model."
          />
        </div>
        <TransitionFlowChart
          transitions={activity.transitions}
          colors={colors}
          totalSwitches={totalSwitches}
        />
        {activity.transitions.length ? (
          <div className="border-t border-border">
            {activity.transitions.length > INITIAL_TRANSITION_ROWS ? (
              <div className="flex justify-end border-b border-border px-4 py-2">
                <button
                  type="button"
                  onClick={() => setShowAllTransitions((current) => !current)}
                  aria-expanded={showAllTransitions}
                  className="h-8 shrink-0 rounded-md border border-input px-3 text-[13px] font-medium text-foreground hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  {showAllTransitions
                    ? "Show Top Transitions"
                    : "Show All Transitions"}
                </button>
              </div>
            ) : null}
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-xs">
                <caption className="sr-only">
                  Exact observed model transitions and their context
                </caption>
                <thead className="border-b border-border bg-muted/20 text-xs text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-4 py-2 font-normal">
                      Route Change
                    </th>
                    <SortableTableHeader
                      column="occurrences"
                      label="Occurrences"
                      sort={transitionSort}
                      defaultDirection={TRANSITION_SORT_DEFAULTS.occurrences}
                      align="right"
                      onSort={(column) =>
                        setTransitionSort((current) =>
                          nextTableSort(
                            current,
                            column,
                            TRANSITION_SORT_DEFAULTS,
                          ),
                        )
                      }
                    />
                    <SortableTableHeader
                      column="conversations"
                      label="Conversations"
                      sort={transitionSort}
                      defaultDirection={TRANSITION_SORT_DEFAULTS.conversations}
                      align="right"
                      onSort={(column) =>
                        setTransitionSort((current) =>
                          nextTableSort(
                            current,
                            column,
                            TRANSITION_SORT_DEFAULTS,
                          ),
                        )
                      }
                    />
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {transitionRows.map((transition) => (
                    <TransitionTableRow
                      key={JSON.stringify([
                        transition.from_provider,
                        transition.from_model,
                        transition.from_thinking_level,
                        transition.to_provider,
                        transition.to_model,
                        transition.to_thinking_level,
                      ])}
                      transition={transition}
                      totalSwitches={totalSwitches}
                      colors={colors}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}

function ModelPerformanceRow({
  model,
  color,
}: {
  model: RoutingActivityModel;
  color: string;
}) {
  const spend =
    model.provider_spend_usd === null
      ? null
      : Number(model.provider_spend_usd);
  return (
    <tr className="hover:bg-muted/20">
      <th scope="row" className="max-w-72 px-4 py-3 font-normal">
        <span className="flex min-w-0 items-center gap-2">
          <span
            className="size-2 shrink-0"
            style={{ backgroundColor: color }}
            aria-hidden="true"
          />
          <span className="truncate" title={model.model}>
            {model.model === "selector-unresolved"
              ? "Selector Unresolved"
              : model.model}
          </span>
        </span>
      </th>
      <td className="px-4 py-3 text-muted-foreground">
        {model.thinking_level === null
          ? "—"
          : thinkingLevelLabel(model.thinking_level)}
      </td>
      <td className="px-4 py-3 text-muted-foreground">
        {formatProviderName(model.provider)}
      </td>
      <td className="px-4 py-3 text-right tabular-nums">
        {formatNumber(model.model_steps)}
      </td>
      <td className="px-4 py-3 text-right tabular-nums">
        {formatNumber(model.provider_total_tokens)}
      </td>
      <td className="px-4 py-3 text-right tabular-nums">
        {spend === null ? "—" : formatUsd(spend, true)}
      </td>
      <td className="px-4 py-3 text-right tabular-nums">
        {model.provider_cost_per_step_usd === null
          ? "—"
          : formatUsd(Number(model.provider_cost_per_step_usd), true)}
      </td>
      <td
        className={`px-4 py-3 text-right tabular-nums${savingsToneClass(
          model.savings_vs_most_expensive_usd
        )}`}
      >
        {formatSavings(model.savings_vs_most_expensive_usd)}
      </td>
      <td className="px-4 py-3 text-right tabular-nums">
        {model.provider_latency_p95_ms === null
          ? "—"
          : formatMilliseconds(model.provider_latency_p95_ms)}
      </td>
      <td
        className={
          model.non_completed_steps
            ? "px-4 py-3 text-right tabular-nums text-red-300"
            : "px-4 py-3 text-right tabular-nums"
        }
      >
        {formatPercent(model.non_completion_rate)}
      </td>
    </tr>
  );
}

function TransitionTableRow({
  transition,
  totalSwitches,
  colors,
}: {
  transition: RoutingActivityModelTransition;
  totalSwitches: number;
  colors: Map<string, string>;
}) {
  return (
    <tr className="hover:bg-muted/20">
      <th scope="row" className="px-4 py-3 font-normal">
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-3">
          <ModelIdentity
            model={transition.from_model}
            thinkingLevel={transition.from_thinking_level}
            provider={transition.from_provider}
            color={
              colors.get(
                modelRouteKey(
                  transition.from_model,
                  transition.from_thinking_level,
                  transition.from_provider,
                ),
              ) ?? OTHER_MODELS_COLOR
            }
          />
          <ArrowRight
            className="size-4 shrink-0 text-foreground/70"
            strokeWidth={2.25}
            aria-hidden="true"
          />
          <ModelIdentity
            model={transition.to_model}
            thinkingLevel={transition.to_thinking_level}
            provider={transition.to_provider}
            color={
              colors.get(
                modelRouteKey(
                  transition.to_model,
                  transition.to_thinking_level,
                  transition.to_provider,
                ),
              ) ?? OTHER_MODELS_COLOR
            }
          />
        </div>
      </th>
      <td className="px-4 py-3 text-right tabular-nums">
        <span className="inline-flex items-baseline justify-end gap-1 text-foreground">
          {formatNumber(transition.occurrences)}
          <span className="text-[11px] text-muted-foreground">
            (
            {totalSwitches ? formatPercent(transition.switch_share) : "—"}
            )
          </span>
        </span>
      </td>
      <td className="px-4 py-3 text-right tabular-nums">
        {formatNumber(transition.conversations)}
      </td>
    </tr>
  );
}

function ModelIdentity({
  model,
  thinkingLevel,
  provider,
  color,
}: {
  model: string;
  thinkingLevel: ReasoningEffort | null;
  provider: string;
  color: string;
}) {
  const subtitle =
    thinkingLevel === null
      ? formatProviderName(provider)
      : `${thinkingLevelLabel(thinkingLevel)} · ${formatProviderName(provider)}`;
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span
        className="size-2 shrink-0"
        style={{ backgroundColor: color }}
        aria-hidden="true"
      />
      <span className="min-w-0">
        <span className="block truncate text-foreground" title={model}>
          {model}
        </span>
        <span
          className="mt-0.5 block truncate text-[11px] text-muted-foreground"
          title={subtitle}
        >
          {subtitle}
        </span>
      </span>
    </span>
  );
}

type ColorRoute = {
  model: string;
  thinking_level: ReasoningEffort | null;
  provider: string;
};

function colorRoutes(activity: RoutingActivityModels): ColorRoute[] {
  const routes: ColorRoute[] = [];
  const seen = new Set<string>();
  for (const model of activity.models) {
    if (!model.provider) continue;
    seen.add(modelRouteKey(model.model, model.thinking_level, model.provider));
    routes.push({
      model: model.model,
      thinking_level: model.thinking_level,
      provider: model.provider,
    });
  }

  const transitionVolumes = new Map<string, ColorRoute & { volume: number }>();
  for (const transition of activity.transitions) {
    for (const endpoint of [
      {
        model: transition.from_model,
        thinking_level: transition.from_thinking_level,
        provider: transition.from_provider,
      },
      {
        model: transition.to_model,
        thinking_level: transition.to_thinking_level,
        provider: transition.to_provider,
      },
    ]) {
      const key = modelRouteKey(
        endpoint.model,
        endpoint.thinking_level,
        endpoint.provider,
      );
      if (seen.has(key)) continue;
      const current = transitionVolumes.get(key);
      transitionVolumes.set(key, {
        ...endpoint,
        volume: (current?.volume ?? 0) + transition.occurrences,
      });
    }
  }

  return routes.concat(
    Array.from(transitionVolumes.values())
      .sort(
        (left, right) =>
          right.volume - left.volume ||
          modelRouteKey(
            left.model,
            left.thinking_level,
            left.provider,
          ).localeCompare(
            modelRouteKey(right.model, right.thinking_level, right.provider),
          ),
      )
      .map(({ volume: _volume, ...route }) => route),
  );
}

function formatMilliseconds(value: number): string {
  if (value < 1_000) return `${formatNumber(value)}ms`;
  const seconds = value / 1_000;
  return `${seconds >= 10 ? seconds.toFixed(1) : seconds.toFixed(2)}s`;
}

function savingsToneClass(savings: string | null): string {
  if (savings === null) return "";
  const value = Number(savings);
  if (value > 0) return " text-brand";
  // Negative savings mean the router spent more than a sticky run on the most
  // expensive enabled model would have (cold cache re-entries).
  if (value < 0) return " text-red-300";
  return "";
}

function formatSavings(savings: string | null): string {
  if (savings === null) return "—";
  return formatUsd(Number(savings), true);
}

function providerFilterValue(provider: string | null): string {
  return provider ?? NO_PROVIDER;
}

function ModelsRoutingSkeleton() {
  return (
    <div className="space-y-6" aria-label="Loading models and routing activity">
      <div className="grid gap-px border border-border bg-border sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <div key={index} className="bg-card px-4 py-3">
            <Skeleton className="h-3 w-36" />
            <Skeleton className="mt-2 h-6 w-20" />
            <Skeleton className="mt-2 h-3 w-44" />
          </div>
        ))}
      </div>
      {Array.from({ length: 3 }, (_, index) => (
        <Panel key={index} className="p-4">
          <Skeleton className="h-4 w-48" />
          <Skeleton className="mt-2 h-3 w-80 max-w-full" />
          <Skeleton className="mt-6 h-64 w-full" />
        </Panel>
      ))}
    </div>
  );
}

import { useMemo, useState } from "react";
import { ArrowRight } from "lucide-react";
import {
  ResponsiveContainer,
  Sankey,
  type SankeyData,
  type SankeyLinkProps,
  type SankeyNodeProps,
} from "recharts";

import type { RoutingActivityModelTransition } from "@/lib/routingActivity";
import { routeLabel } from "@/lib/reasoning";
import {
  formatNumber,
  formatPercent,
  formatProviderName,
} from "@/routes/observability/activityMetrics";
import {
  OTHER_MODELS_COLOR,
  modelRouteKey,
} from "@/routes/observability/modelColors";

const OTHER_ROUTE = "other-models";

type FlowNode = {
  name: string;
  model: string;
  provider: string | null;
  side: "source" | "target";
  color: string;
};

type FlowLink = {
  source: number;
  target: number;
  value: number;
  key: string;
  fromModel: string;
  fromProvider: string | null;
  fromColor: string;
  toModel: string;
  toProvider: string | null;
  toColor: string;
};

type ActiveFlow = Pick<
  FlowLink,
  | "key"
  | "fromModel"
  | "fromProvider"
  | "fromColor"
  | "toModel"
  | "toProvider"
  | "toColor"
  | "value"
>;

type FlowTooltip = {
  flow: ActiveFlow;
  x: number;
  y: number;
  alignRight: boolean;
  alignUp: boolean;
  compact: boolean;
};

export function TransitionFlowChart({
  transitions,
  colors,
  totalSwitches,
}: {
  transitions: RoutingActivityModelTransition[];
  colors: Map<string, string>;
  totalSwitches: number;
}) {
  const [tooltip, setTooltip] = useState<FlowTooltip | null>(null);
  const { data, maxSideNodes } = useMemo(
    () => buildFlowData(transitions, colors),
    [colors, transitions],
  );
  const chartHeight = Math.max(280, maxSideNodes * 46);
  const activateTooltip = (
    flow: ActiveFlow,
    clientX: number,
    clientY: number,
  ) => {
    const compact = window.innerWidth < 640;
    const alignRight = !compact && clientX > window.innerWidth / 2;
    const alignUp = clientY > window.innerHeight - 120;
    setTooltip({
      flow,
      x: compact ? 8 : clientX + (alignRight ? -12 : 12),
      y: clientY + (alignUp ? -12 : 12),
      alignRight,
      alignUp,
      compact,
    });
  };

  if (data.links.length === 0) {
    return (
      <div className="flex min-h-64 items-center justify-center px-4 text-center text-xs text-muted-foreground">
        No model or thinking level switches in the current filters.
      </div>
    );
  }

  return (
    <div>
      <div className="overflow-x-auto">
        <div
          className="min-w-[760px] px-3 py-4"
          style={{ height: chartHeight + 32 }}
          role="img"
          aria-label="Directed model transition flow. Connection thickness represents observed switch count."
          onMouseDown={(event) => event.preventDefault()}
        >
          <ResponsiveContainer width="100%" height="100%">
            <Sankey
              data={data}
              node={(props) => <TransitionNode {...props} />}
              link={(props) => (
                <TransitionLink
                  {...props}
                  activeKey={tooltip?.flow.key ?? null}
                  onActivate={activateTooltip}
                  onDeactivate={() => setTooltip(null)}
                />
              )}
              nodePadding={18}
              nodeWidth={8}
              linkCurvature={0.55}
              iterations={48}
              sort={false}
              margin={{ top: 8, right: 170, bottom: 8, left: 170 }}
            />
          </ResponsiveContainer>
        </div>
      </div>
      {tooltip ? (
        <div
          role="tooltip"
          className="pointer-events-none fixed z-50 max-w-[calc(100vw-1rem)]"
          style={{
            left: tooltip.compact ? 8 : tooltip.x,
            right: tooltip.compact ? 8 : undefined,
            top: tooltip.y,
            transform: `translate(${tooltip.alignRight ? "-100%" : "0"}, ${tooltip.alignUp ? "-100%" : "0"})`,
          }}
        >
          <TransitionTooltipCard
            flow={tooltip.flow}
            totalSwitches={totalSwitches}
          />
        </div>
      ) : null}
    </div>
  );
}

function TransitionTooltipCard({
  flow,
  totalSwitches,
}: {
  flow: ActiveFlow;
  totalSwitches: number;
}) {
  return (
    <div className="min-w-0 rounded-lg border border-border bg-popover px-3 py-2 text-xs shadow-lg shadow-black/40">
      <div className="flex min-w-0 items-center gap-2">
        <HoverRoute
          model={flow.fromModel}
          provider={flow.fromProvider}
          color={flow.fromColor}
        />
        <ArrowRight
          className="size-4 shrink-0 text-brand"
          strokeWidth={2}
          aria-hidden="true"
        />
        <HoverRoute
          model={flow.toModel}
          provider={flow.toProvider}
          color={flow.toColor}
        />
      </div>
      <div className="mt-1 tabular-nums text-muted-foreground">
        {formatNumber(flow.value)} {flow.value === 1 ? "Switch" : "Switches"}
        <span aria-hidden="true"> · </span>
        {totalSwitches > 0 ? formatPercent(flow.value / totalSwitches) : "—"}
      </div>
    </div>
  );
}

function HoverRoute({
  model,
  provider,
  color,
}: {
  model: string;
  provider: string | null;
  color: string;
}) {
  return (
    <span className="flex min-w-0 items-baseline gap-1">
      <span
        className="max-w-80 truncate font-medium"
        style={{ color }}
        title={model}
      >
        {model}
      </span>
      {provider ? (
        <span className="shrink-0 text-muted-foreground">
          [{formatProviderName(provider)}]
        </span>
      ) : null}
    </span>
  );
}

function TransitionNode({ x, y, width, height, payload }: SankeyNodeProps) {
  const node = payload as typeof payload & FlowNode;
  const source = node.side === "source";
  const textX = source ? x - 10 : x + width + 10;
  const anchor = source ? "end" : "start";
  const model = truncate(node.model, 32);
  const provider = node.provider ? formatProviderName(node.provider) : "";

  return (
    <g>
      <rect
        x={x}
        y={y}
        width={width}
        height={Math.max(2, height)}
        fill={node.color}
      />
      <text
        x={textX}
        y={y + height / 2 - (provider ? 3 : -3)}
        textAnchor={anchor}
        dominantBaseline="central"
        fill="hsl(var(--foreground))"
        fontSize={11}
      >
        {model}
      </text>
      {provider ? (
        <text
          x={textX}
          y={y + height / 2 + 11}
          textAnchor={anchor}
          dominantBaseline="central"
          fill="hsl(var(--muted-foreground))"
          fontSize={9}
        >
          {provider}
        </text>
      ) : null}
    </g>
  );
}

function TransitionLink({
  sourceX,
  sourceY,
  sourceControlX,
  targetX,
  targetY,
  targetControlX,
  linkWidth,
  payload,
  activeKey,
  onActivate,
  onDeactivate,
}: SankeyLinkProps & {
  activeKey: string | null;
  onActivate: (flow: ActiveFlow, clientX: number, clientY: number) => void;
  onDeactivate: () => void;
}) {
  const link = payload as typeof payload & FlowLink;
  const source = link.source as typeof link.source & FlowNode;
  const flow: ActiveFlow = {
    key: link.key,
    fromModel: link.fromModel,
    fromProvider: link.fromProvider,
    fromColor: link.fromColor,
    toModel: link.toModel,
    toProvider: link.toProvider,
    toColor: link.toColor,
    value: link.value,
  };
  const active = activeKey === link.key;
  const path = `M${sourceX},${sourceY} C${sourceControlX},${sourceY} ${targetControlX},${targetY} ${targetX},${targetY}`;

  return (
    <path
      d={path}
      fill="none"
      stroke={source.color}
      strokeWidth={Math.max(1, linkWidth)}
      strokeOpacity={active ? 0.72 : 0.42}
      tabIndex={0}
      aria-label={`${providerRouteLabel(link.fromModel, link.fromProvider)} to ${providerRouteLabel(link.toModel, link.toProvider)}: ${formatNumber(link.value)} switches`}
      onMouseEnter={(event) => onActivate(flow, event.clientX, event.clientY)}
      onMouseMove={(event) => onActivate(flow, event.clientX, event.clientY)}
      onMouseLeave={onDeactivate}
      onFocus={(event) => {
        const bounds = event.currentTarget.getBoundingClientRect();
        onActivate(
          flow,
          bounds.left + bounds.width / 2,
          bounds.top + bounds.height / 2,
        );
      }}
      onBlur={onDeactivate}
      className="focus:outline-none"
    />
  );
}

function buildFlowData(
  transitions: RoutingActivityModelTransition[],
  colors: Map<string, string>,
): { data: SankeyData; maxSideNodes: number } {
  const grouped = new Map<
    string,
    {
      fromKey: string;
      fromModel: string;
      fromProvider: string | null;
      toKey: string;
      toModel: string;
      toProvider: string | null;
      value: number;
    }
  >();

  for (const transition of transitions) {
    const fromRoute = modelRouteKey(
      transition.from_model,
      transition.from_thinking_level,
      transition.from_provider,
    );
    const toRoute = modelRouteKey(
      transition.to_model,
      transition.to_thinking_level,
      transition.to_provider,
    );
    const fromVisible = colors.has(fromRoute);
    const toVisible = colors.has(toRoute);
    const fromKey = fromVisible ? fromRoute : OTHER_ROUTE;
    const toKey = toVisible ? toRoute : OTHER_ROUTE;
    const edgeKey = JSON.stringify([fromKey, toKey]);
    const current = grouped.get(edgeKey);
    grouped.set(edgeKey, {
      fromKey,
      fromModel: fromVisible
        ? routeLabel(transition.from_model, transition.from_thinking_level)
        : "Other Models",
      fromProvider: fromVisible ? transition.from_provider : null,
      toKey,
      toModel: toVisible
        ? routeLabel(transition.to_model, transition.to_thinking_level)
        : "Other Models",
      toProvider: toVisible ? transition.to_provider : null,
      value: (current?.value ?? 0) + transition.occurrences,
    });
  }

  const edges = Array.from(grouped.values()).sort(
    (left, right) =>
      right.value - left.value ||
      left.fromModel.localeCompare(right.fromModel) ||
      left.toModel.localeCompare(right.toModel),
  );
  const sourceTotals = routeTotals(edges, "from");
  const targetTotals = routeTotals(edges, "to");
  const sourceKeys = sortedRouteKeys(sourceTotals);
  const targetKeys = sortedRouteKeys(targetTotals);
  const nodes: FlowNode[] = [
    ...sourceKeys.map((key) => flowNode(edges, key, "source", colors)),
    ...targetKeys.map((key) => flowNode(edges, key, "target", colors)),
  ];
  const sourceIndexes = new Map(sourceKeys.map((key, index) => [key, index]));
  const targetIndexes = new Map(
    targetKeys.map((key, index) => [key, sourceKeys.length + index]),
  );
  const links: FlowLink[] = edges.map((edge) => ({
    source: sourceIndexes.get(edge.fromKey)!,
    target: targetIndexes.get(edge.toKey)!,
    value: edge.value,
    key: JSON.stringify([edge.fromKey, edge.toKey]),
    fromModel: edge.fromModel,
    fromProvider: edge.fromProvider,
    fromColor: colors.get(edge.fromKey) ?? OTHER_MODELS_COLOR,
    toModel: edge.toModel,
    toProvider: edge.toProvider,
    toColor: colors.get(edge.toKey) ?? OTHER_MODELS_COLOR,
  }));

  return {
    data: { nodes, links },
    maxSideNodes: Math.max(sourceKeys.length, targetKeys.length),
  };
}

function routeTotals(
  edges: Array<{
    fromKey: string;
    toKey: string;
    value: number;
  }>,
  side: "from" | "to",
): Map<string, number> {
  const totals = new Map<string, number>();
  for (const edge of edges) {
    const key = side === "from" ? edge.fromKey : edge.toKey;
    totals.set(key, (totals.get(key) ?? 0) + edge.value);
  }
  return totals;
}

function sortedRouteKeys(totals: Map<string, number>): string[] {
  return Array.from(totals)
    .sort(
      ([leftKey, leftValue], [rightKey, rightValue]) =>
        rightValue - leftValue || leftKey.localeCompare(rightKey),
    )
    .map(([key]) => key);
}

function flowNode(
  edges: Array<{
    fromKey: string;
    fromModel: string;
    fromProvider: string | null;
    toKey: string;
    toModel: string;
    toProvider: string | null;
  }>,
  key: string,
  side: "source" | "target",
  colors: Map<string, string>,
): FlowNode {
  const edge = edges.find((candidate) =>
    side === "source" ? candidate.fromKey === key : candidate.toKey === key,
  );
  const model =
    side === "source" ? (edge?.fromModel ?? key) : (edge?.toModel ?? key);
  const provider =
    side === "source"
      ? (edge?.fromProvider ?? null)
      : (edge?.toProvider ?? null);
  return {
    name: providerRouteLabel(model, provider),
    model,
    provider,
    side,
    color: colors.get(key) ?? OTHER_MODELS_COLOR,
  };
}

function providerRouteLabel(model: string, provider: string | null): string {
  return provider ? `${model} [${formatProviderName(provider)}]` : model;
}

function truncate(value: string, maxLength: number): string {
  return value.length > maxLength
    ? `${value.slice(0, Math.max(1, maxLength - 1))}…`
    : value;
}

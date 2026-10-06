import { useEffect, useRef, useState, type CSSProperties } from "react";
import { ParetoPlot } from "@mupt-ai/dari-pareto";

import {
  formatCost,
  formatResultScore,
  type EvalResultRow,
} from "@/lib/evalResults";
import { thinkingLevelLabel } from "@/lib/reasoning";

/** The plot's colors and fonts, from the app's theme tokens. */
const PLOT_THEME = {
  "--pareto-background": "hsl(var(--card))",
  "--pareto-tooltip-background": "hsl(var(--popover))",
  "--pareto-foreground": "hsl(var(--foreground))",
  "--pareto-muted": "hsl(var(--muted-foreground))",
  "--pareto-grid": "hsl(var(--border))",
  "--pareto-point": "hsl(var(--muted-foreground))",
  "--pareto-frontier": "hsl(var(--brand))",
  "--pareto-frontier-line": "hsl(var(--brand))",
  "--pareto-glow": "hsl(var(--brand) / 0.6)",
  "--pareto-frontier-dash": "none",
  "--pareto-frontier-width": "1.5px",
  "--pareto-font-family": '"JetBrains Mono", ui-monospace, monospace',
  "--pareto-label-font-family": '"JetBrains Mono", ui-monospace, monospace',
} as CSSProperties;

/**
 * Score against cost per task, one point per priced row, colored by model vendor. It reports
 * the point under the pointer and the rows a vendor chip highlights, so the table can mark them.
 */
export function EvalResultsChart({
  rows,
  minScore,
  maxScore,
  selectedId,
  onActiveChange,
  onHighlightChange,
}: {
  rows: EvalResultRow[];
  minScore: number;
  maxScore: number;
  selectedId: string | null;
  onActiveChange: (id: string | null) => void;
  onHighlightChange: (ids: ReadonlySet<string> | null) => void;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(880);
  useEffect(() => {
    const element = frame.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.max(320, entry.contentRect.width));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const narrow = width < 560;
  const percent = minScore === 0 && maxScore === 100;
  const lowest = Math.min(...rows.map((row) => row.score));

  return (
    <div ref={frame}>
      <ParetoPlot
        title="Score versus cost per task for every priced model"
        showTitle={false}
        showLegend={false}
        showTooltip
        tooltipStyle="label"
        showPointLabels="none"
        frontierLabel="PARETO FRONTIER"
        showGroups
        groupOrder={{ rest: "count" }}
        labelPlacement="auto"
        hoverRadius={36}
        width={width}
        height={narrow ? 420 : 440}
        textScale={narrow ? 1.25 : 1.1}
        style={PLOT_THEME}
        selectedId={selectedId}
        onActivePointChange={(point) => onActiveChange(point?.id ?? null)}
        onHighlightChange={(points) =>
          onHighlightChange(points ? new Set(points.map((point) => point.id)) : null)
        }
        points={rows.flatMap((row) =>
          row.cost === null
            ? []
            : [
                {
                  id: row.id,
                  label: row.label,
                  ...(row.thinkingLevel
                    ? { note: thinkingLevelLabel(row.thinkingLevel) }
                    : {}),
                  x: row.cost,
                  y: row.score,
                  color: row.vendor.color,
                  group: row.vendor.name,
                  description: [
                    row.notes,
                    row.costEstimated ? "Estimated cost" : null,
                  ]
                    .filter(Boolean)
                    .join(" · "),
                },
              ],
        )}
        xAxis={{
          label: "Cost per Task",
          objective: "minimize",
          // Costs span orders of magnitude; on a log axis equal distances are equal price ratios.
          scale: "log",
          nice: true,
          ticks: narrow ? 4 : 6,
          tickMarks: true,
          format: (value) => (value === 0 ? "$0.00" : formatCost(value)),
        }}
        yAxis={{
          label: "Score",
          objective: "maximize",
          // Percent scores get headroom above 100 so the top points clear the edge.
          ...(percent
            ? { domain: [Math.max(0, Math.floor((lowest - 10) / 10) * 10), 104] as const }
            : {}),
          nice: true,
          ticks: 6,
          format: (value) =>
            percent && value > 100 ? "" : formatResultScore(value),
        }}
      />
    </div>
  );
}

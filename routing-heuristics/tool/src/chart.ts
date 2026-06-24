import type { CurveResult, CurveSeriesKey } from "./core/types";
import { formatTokens, formatUsd } from "./core/calculator";

type SeriesDef = {
  key: CurveSeriesKey;
  label: string;
  className: string;
};

const SERIES: SeriesDef[] = [
  { key: "stayCumulative", label: "Stay Cached", className: "series-current" },
  { key: "switchWarmCumulative", label: "Switch Then Warm", className: "series-warm" },
  { key: "switchColdCumulative", label: "Always Cold", className: "series-cold" },
  { key: "partialHitCumulative", label: "Partial Hit", className: "series-partial" },
  { key: "noCacheCumulative", label: "No Cache", className: "series-baseline" }
];

export function renderCurveChart(result: CurveResult): string {
  const width = 960;
  const height = 360;
  const pad = { top: 22, right: 30, bottom: 48, left: 68 };
  const plotWidth = width - pad.left - pad.right;
  const plotHeight = height - pad.top - pad.bottom;
  const maxTurn = Math.max(...result.points.map((point) => point.turn), 1);
  const maxCost = Math.max(
    ...result.points.flatMap((point) => SERIES.map((series) => point[series.key])),
    0.0001
  );

  const x = (turn: number) => pad.left + ((turn - 1) / Math.max(1, maxTurn - 1)) * plotWidth;
  const y = (cost: number) => pad.top + plotHeight - (cost / maxCost) * plotHeight;
  const yTicks = Array.from({ length: 5 }, (_, index) => (maxCost / 4) * index);
  const xTicks = tickTurns(maxTurn);

  return `
    <figure class="curve-figure">
      <svg viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="curve-title curve-desc">
        <title id="curve-title">Cached cost versus switching cost curve</title>
        <desc id="curve-desc">Cumulative projected cost for staying cached, switching and warming, always-cold switching, partial cache hits, and no-cache baseline.</desc>
        <g class="chart-grid">
          ${yTicks
            .map(
              (tick) => `
              <line x1="${pad.left}" x2="${width - pad.right}" y1="${y(tick)}" y2="${y(tick)}" />
              <text x="${pad.left - 10}" y="${y(tick) + 4}" text-anchor="end">${formatUsd(tick)}</text>`
            )
            .join("")}
          ${xTicks
            .map(
              (tick) => `
              <line x1="${x(tick)}" x2="${x(tick)}" y1="${pad.top}" y2="${height - pad.bottom}" />
              <text x="${x(tick)}" y="${height - 22}" text-anchor="middle">${tick}</text>`
            )
            .join("")}
        </g>
        <line class="axis" x1="${pad.left}" x2="${width - pad.right}" y1="${height - pad.bottom}" y2="${height - pad.bottom}" />
        <line class="axis" x1="${pad.left}" x2="${pad.left}" y1="${pad.top}" y2="${height - pad.bottom}" />
        ${SERIES.map((series) => linePath(result, series, x, y)).join("")}
        ${result.breakEvenTurn ? renderBreakEven(result, x(result.breakEvenTurn), y, pad, plotHeight) : ""}
        <text class="axis-label" x="${width / 2}" y="${height - 4}" text-anchor="middle">Future Turn</text>
        <text class="axis-label axis-label-y" x="14" y="${height / 2}" text-anchor="middle">Cumulative Cost</text>
      </svg>
      <figcaption>
        ${SERIES.map((series) => `<span class="legend-item ${series.className}"><span></span>${series.label}</span>`).join("")}
      </figcaption>
    </figure>
  `;
}

export function renderSummary(result: CurveResult): string {
  const first = result.points[0];
  const final = result.points[result.points.length - 1];
  const switchPenalty = first.switchColdMarginal - first.stayMarginal;
  const finalDelta = final.switchWarmCumulative - final.stayCumulative;
  return `
    <div class="summary-grid" aria-label="Scenario summary">
      <section class="metric-panel">
        <span>Switch Penalty Now</span>
        <strong>${formatUsd(switchPenalty)}</strong>
        <p>${switchPenalty > 0 ? "Candidate starts more expensive because its cache is cold." : "Candidate is cheaper immediately."}</p>
      </section>
      <section class="metric-panel">
        <span>Break-Even Turn</span>
        <strong>${result.breakEvenTurn ?? "None"}</strong>
        <p>${result.breakEvenTurn ? "Switch Then Warm becomes cheaper by this turn." : "Current cached path remains cheaper in horizon."}</p>
      </section>
      <section class="metric-panel">
        <span>Projected Delta</span>
        <strong>${formatUsd(finalDelta)}</strong>
        <p>Switch Then Warm minus Stay Cached after ${final.turn} turns.</p>
      </section>
      <section class="metric-panel">
        <span>First-Turn Expected Cache</span>
        <strong>${formatTokens(first.cachedTokens)}</strong>
        <p>Probability-weighted cached tokens on the current model.</p>
      </section>
    </div>
  `;
}

function linePath(
  result: CurveResult,
  series: SeriesDef,
  x: (turn: number) => number,
  y: (cost: number) => number
): string {
  const d = result.points
    .map((point, index) => `${index === 0 ? "M" : "L"} ${x(point.turn).toFixed(2)} ${y(point[series.key]).toFixed(2)}`)
    .join(" ");
  return `<path class="series ${series.className}" d="${d}" />`;
}

function renderBreakEven(
  result: CurveResult,
  cx: number,
  y: (cost: number) => number,
  pad: { top: number },
  plotHeight: number
): string {
  const point = result.points.find((candidate) => candidate.turn === result.breakEvenTurn);
  if (!point) return "";
  return `
    <g class="break-even">
      <line x1="${cx}" x2="${cx}" y1="${pad.top}" y2="${pad.top + plotHeight}" />
      <circle cx="${cx}" cy="${y(point.switchWarmCumulative)}" r="5" />
      <text x="${cx + 10}" y="${y(point.switchWarmCumulative) - 10}">break-even</text>
    </g>
  `;
}

function tickTurns(maxTurn: number): number[] {
  const wanted = [1, Math.ceil(maxTurn * 0.25), Math.ceil(maxTurn * 0.5), Math.ceil(maxTurn * 0.75), maxTurn];
  return [...new Set(wanted)].filter((turn) => turn >= 1 && turn <= maxTurn);
}

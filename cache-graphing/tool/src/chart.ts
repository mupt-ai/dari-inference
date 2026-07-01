import uPlot from "uplot";

import type { CurveResult, CurveSeriesKey } from "./core/types";
import { formatTokens, formatUsd } from "./core/calculator";
import { shortModelLabel } from "./core/pricing";

export type ScenarioLabels = {
  stay: string;
  switchWarm: string;
  switchCold: string;
  noCache: string;
  switchColdStart: string;
};

// Scenario labels woven with the actual model names, shared by the legend, the
// hover cards, and the first-turn breakdown so they always read consistently.
export function scenarioLabels(result: CurveResult): ScenarioLabels {
  const current = shortModelLabel(result.currentModel);
  const candidate = shortModelLabel(result.candidateModel);
  return {
    stay: `Stay on ${current}, Cached`,
    switchWarm: `Switch to ${candidate}, Becomes Warm`,
    switchCold: `Switch to ${candidate}, Always Cold`,
    noCache: `Stay on ${current}, Never Cached`,
    switchColdStart: `Switch to ${candidate}, Cold Start`
  };
}

type SeriesDef = {
  key: CurveSeriesKey;
  labelKey: keyof ScenarioLabels;
  color: string;
  desc: string;
};

const SERIES: SeriesDef[] = [
  {
    key: "stayCumulative",
    labelKey: "stay",
    color: "#f6b342",
    desc: "Keep the current model. Its cached prefix stays warm, so the stable tokens read at the cheaper cached rate every turn — your status-quo cost."
  },
  {
    key: "switchWarmCumulative",
    labelKey: "switchWarm",
    color: "#67c587",
    desc: "Switch to the candidate now. Turn 1 is a cold start (the whole prefix is ingested), then its cache warms up and later turns read cached — the realistic cost of switching."
  },
  {
    key: "switchColdCumulative",
    labelKey: "switchCold",
    color: "#ef6f6c",
    desc: "Switch to the candidate but it never gets a cache hit (e.g. cross-provider). The pessimistic upper bound on the switch cost."
  },
  {
    key: "noCacheCumulative",
    labelKey: "noCache",
    color: "#6fb7d9",
    desc: "Prompt caching disabled entirely — every turn pays the full uncached input rate. The baseline that shows how much caching saves."
  }
];

const FONT = "12px 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace";
const AXIS_STROKE = "#a9a29a";
const GRID_STROKE = "#221f1a";
const BREAK_EVEN_STROKE = "#f0eeeb";
const CHART_HEIGHT = 340;
const TOKEN_FILL_ALPHA = 0.13;

export type CurveChart = {
  update(result: CurveResult): void;
  destroy(): void;
};

// Mounts a uPlot line chart into `container` and returns a controller. Live
// edits call update() (uPlot.setData — fast, keeps zoom/cursor); a full re-render
// destroys and recreates via createCurveChart again.
export function createCurveChart(container: HTMLElement, result: CurveResult): CurveChart {
  let current = result;
  const labels = scenarioLabels(result);
  // Data extent used to clamp zoom-out/pan so the view can't drift past the data.
  let bounds = dataBounds(result);
  const spline = typeof uPlot.paths.spline === "function" ? uPlot.paths.spline() : undefined;

  // Annotation nodes: data points the user clicked, drawn as a fixed-size marker +
  // value label. Keyed "seriesIdx:dataIdx" so a second click toggles it off. They
  // are drawn in screen pixels (constant size) and only when inside the zoom view.
  const nodes = new Set<string>();
  let tooltipEl: HTMLElement | null = null;

  const options: uPlot.Options = {
    width: chartWidth(container),
    height: CHART_HEIGHT,
    // Extra right padding so the final x tick label (e.g. "1000") isn't clipped.
    padding: [10, 20, 0, 0],
    cursor: {
      points: { size: 7 },
      // Built-in drag-zoom disabled; we run a custom edge-clamped selection below
      // so the box keeps tracking the cursor even outside the plot.
      drag: { x: false, y: false }
    },
    legend: { live: true },
    scales: {
      x: { time: false }
    },
    axes: [
      {
        label: result.xAxisLabel,
        labelSize: 30,
        labelFont: FONT,
        font: FONT,
        stroke: AXIS_STROKE,
        grid: { stroke: GRID_STROKE, width: 1 },
        ticks: { stroke: GRID_STROKE, width: 1, size: 6 },
        incrs: result.chartBasis === "turns" ? [1, 2, 5, 10, 20, 50, 100, 200, 500] : undefined,
        values: (_u, splits) => splits.map((value) => formatAxisX(value, current))
      },
      {
        label: result.yAxisLabel,
        labelSize: 30,
        labelFont: FONT,
        font: FONT,
        size: 66,
        stroke: AXIS_STROKE,
        grid: { stroke: GRID_STROKE, width: 1 },
        ticks: { stroke: GRID_STROKE, width: 1, size: 6 },
        values: (_u, splits) => splits.map(formatAxisUsd)
      }
    ],
    series: [
      { label: result.xValueLabel, value: (_u, value) => (value == null ? "--" : formatCursorX(value, current)) },
      ...SERIES.map((def) => ({
        label: labels[def.labelKey],
        stroke: def.color,
        width: 2,
        paths: spline,
        points: { show: false },
        value: (_self: uPlot, value: number | null) => (value == null ? "--" : formatUsd(value))
      }))
    ],
    hooks: {
      draw: [(u) => drawTokenFills(u, current), (u) => drawBreakEven(u, current), (u) => drawNodes(u, nodes)],
      // DOM-only tooltip update (no canvas redraw → no zoom interference / snap).
      setCursor: [(u) => updateTooltip(u, tooltipEl, container, current)]
    }
  };

  const chart = new uPlot(options, toData(result), container);

  tooltipEl = document.createElement("div");
  tooltipEl.className = "chart-tooltip";
  tooltipEl.hidden = true;
  container.appendChild(tooltipEl);

  // Hover a legend row to show a card describing what that scenario represents.
  const legendTip = document.createElement("div");
  legendTip.className = "legend-tip";
  legendTip.hidden = true;
  container.appendChild(legendTip);
  Array.from(chart.root.querySelectorAll<HTMLElement>(".u-legend .u-series")).forEach((row, idx) => {
    const def = SERIES[idx - 1]; // row 0 is the x ("Turn"/"Tokens") series.
    if (!def) return;
    row.addEventListener("mouseenter", () => {
      legendTip.innerHTML = `<strong>${scenarioLabels(current)[def.labelKey]}</strong>${def.desc}`;
      legendTip.hidden = false;
      const r = row.getBoundingClientRect();
      const c = container.getBoundingClientRect();
      const left = Math.min(r.left - c.left, container.clientWidth - legendTip.offsetWidth - 8);
      legendTip.style.left = `${Math.max(8, left)}px`;
      legendTip.style.top = `${r.top - c.top - legendTip.offsetHeight - 8}px`;
    });
    row.addEventListener("mouseleave", () => {
      legendTip.hidden = true;
    });
  });

  const legend = chart.root.querySelector<HTMLElement>(".u-legend");
  if (legend) layoutLegend(legend, chartWidth(container));

  const resizeObserver = new ResizeObserver(() => {
    chart.setSize({ width: chartWidth(container), height: CHART_HEIGHT });
    if (legend) layoutLegend(legend, chartWidth(container));
  });
  resizeObserver.observe(container);

  // Custom drag-to-zoom box that keeps tracking the cursor even when it leaves the
  // plot (clamped to the edges) — uPlot's built-in selection freezes off-plot.
  const zoomRect = document.createElement("div");
  zoomRect.className = "zoom-rect";
  zoomRect.hidden = true;
  container.appendChild(zoomRect);

  let dragStart: { x: number; y: number } | null = null;
  let dragged = false;
  let panStart:
    | { px: number; py: number; xMin: number; xMax: number; yMin: number; yMax: number; w: number; h: number }
    | null = null;

  // Right-click is the pan gesture, so suppress its context menu.
  chart.over.addEventListener("contextmenu", (event) => event.preventDefault());

  chart.over.addEventListener("mousedown", (event) => {
    // Right-button drag = grab/pan the view.
    if (event.button === 2) {
      const xs = chart.scales.x;
      const ys = chart.scales.y;
      if (xs.min == null || xs.max == null || ys.min == null || ys.max == null) return;
      const rect = chart.over.getBoundingClientRect();
      panStart = { px: event.clientX, py: event.clientY, xMin: xs.min, xMax: xs.max, yMin: ys.min, yMax: ys.max, w: rect.width, h: rect.height };
      chart.over.style.cursor = "grabbing";
      event.preventDefault();
      return;
    }
    if (event.button !== 0) return;
    const rect = chart.over.getBoundingClientRect();
    dragStart = { x: event.clientX - rect.left, y: event.clientY - rect.top };
    dragged = false;
  });
  chart.over.addEventListener("mouseleave", () => {
    if (tooltipEl) tooltipEl.hidden = true;
  });
  chart.over.addEventListener("click", () => {
    // A completed drag-zoom isn't a node click.
    if (dragged) return;
    const series = nearestSeries(chart);
    const idx = chart.cursor.idx;
    if (series === null || idx == null) return;
    const key = `${series}:${idx}`;
    if (nodes.has(key)) nodes.delete(key);
    else nodes.add(key);
    chart.redraw();
  });

  function onMouseMove(event: MouseEvent): void {
    if (panStart) {
      const ddx = ((event.clientX - panStart.px) / panStart.w) * (panStart.xMax - panStart.xMin);
      const ddy = ((event.clientY - panStart.py) / panStart.h) * (panStart.yMax - panStart.yMin);
      const [nxMin, nxMax] = clampPan(panStart.xMin - ddx, panStart.xMax - ddx, bounds.xMin, bounds.xMax);
      const [nyMin, nyMax] = clampPan(panStart.yMin + ddy, panStart.yMax + ddy, bounds.yMin, bounds.yMax);
      chart.batch(() => {
        chart.setScale("x", { min: nxMin, max: nxMax });
        chart.setScale("y", { min: nyMin, max: nyMax });
      });
      return;
    }
    if (!dragStart) return;
    const rect = chart.over.getBoundingClientRect();
    const cx = clampNum(event.clientX - rect.left, 0, rect.width);
    const cy = clampNum(event.clientY - rect.top, 0, rect.height);
    if (Math.abs(cx - dragStart.x) > 4 || Math.abs(cy - dragStart.y) > 4) dragged = true;
    if (!dragged) return;
    if (tooltipEl) tooltipEl.hidden = true;
    const contRect = container.getBoundingClientRect();
    zoomRect.hidden = false;
    zoomRect.style.left = `${rect.left - contRect.left + Math.min(dragStart.x, cx)}px`;
    zoomRect.style.top = `${rect.top - contRect.top + Math.min(dragStart.y, cy)}px`;
    zoomRect.style.width = `${Math.abs(cx - dragStart.x)}px`;
    zoomRect.style.height = `${Math.abs(cy - dragStart.y)}px`;
  }
  document.addEventListener("mousemove", onMouseMove);

  // Scroll/pinch to zoom toward the cursor; Shift+scroll to pan. Sensitivity is
  // scaled by the scroll delta so a mouse wheel (large steps) and a trackpad (many
  // small steps) feel similar. Zoom-out/pan are clamped to the data extent.
  chart.over.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      const xs = chart.scales.x;
      const ys = chart.scales.y;
      if (xs.min == null || xs.max == null || ys.min == null || ys.max == null) return;
      const xMin = xs.min;
      const xMax = xs.max;
      const yMin = ys.min;
      const yMax = ys.max;
      const rect = chart.over.getBoundingClientRect();
      if (event.shiftKey) {
        const dx = ((event.deltaX || event.deltaY) / rect.width) * (xMax - xMin);
        const dy = (event.deltaX ? event.deltaY / rect.height : 0) * (yMax - yMin);
        const [nxMin, nxMax] = clampPan(xMin + dx, xMax + dx, bounds.xMin, bounds.xMax);
        const [nyMin, nyMax] = clampPan(yMin - dy, yMax - dy, bounds.yMin, bounds.yMax);
        chart.batch(() => {
          chart.setScale("x", { min: nxMin, max: nxMax });
          if (dy) chart.setScale("y", { min: nyMin, max: nyMax });
        });
        return;
      }
      let delta = event.deltaY;
      if (event.deltaMode === 1) delta *= 16;
      else if (event.deltaMode === 2) delta *= 400;
      const factor = Math.exp(delta * 0.0018);
      const xVal = chart.posToVal(event.clientX - rect.left, "x");
      const yVal = chart.posToVal(event.clientY - rect.top, "y");
      chart.batch(() => {
        chart.setScale("x", {
          min: Math.max(xVal - (xVal - xMin) * factor, bounds.xMin),
          max: Math.min(xVal + (xMax - xVal) * factor, bounds.xMax)
        });
        chart.setScale("y", {
          min: Math.max(yVal - (yVal - yMin) * factor, bounds.yMin),
          max: Math.min(yVal + (yMax - yVal) * factor, bounds.yMax)
        });
      });
    },
    { passive: false }
  );

  // Release: if a real box was drawn, zoom to it (x+y); then clear the box.
  function onMouseUp(event: MouseEvent): void {
    if (panStart) {
      panStart = null;
      chart.over.style.cursor = "";
      return;
    }
    if (dragStart && dragged) {
      const rect = chart.over.getBoundingClientRect();
      const cx = clampNum(event.clientX - rect.left, 0, rect.width);
      const cy = clampNum(event.clientY - rect.top, 0, rect.height);
      const x0 = Math.min(dragStart.x, cx);
      const x1 = Math.max(dragStart.x, cx);
      const y0 = Math.min(dragStart.y, cy);
      const y1 = Math.max(dragStart.y, cy);
      if (x1 - x0 > 4 && y1 - y0 > 4) {
        chart.batch(() => {
          chart.setScale("x", { min: chart.posToVal(x0, "x"), max: chart.posToVal(x1, "x") });
          chart.setScale("y", { min: chart.posToVal(y1, "y"), max: chart.posToVal(y0, "y") });
        });
      }
    }
    dragStart = null;
    zoomRect.hidden = true;
  }
  document.addEventListener("mouseup", onMouseUp);

  // Double-click resets the view (our custom zoom bypasses uPlot's reset).
  chart.over.addEventListener("dblclick", () => {
    chart.setData(toData(current));
  });

  // r / Esc reset zoom + clear nodes while the pointer is over the chart.
  function onKeyDown(event: KeyboardEvent): void {
    if (!container.matches(":hover")) return;
    if (event.key === "r" || event.key === "R" || event.key === "Escape") {
      nodes.clear();
      // setData (resetScales defaults to true) returns to the full, unzoomed view.
      chart.setData(toData(current));
    }
  }
  document.addEventListener("keydown", onKeyDown);

  return {
    update(next: CurveResult): void {
      current = next;
      bounds = dataBounds(next);
      chart.setData(toData(next));
    },
    destroy(): void {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mouseup", onMouseUp);
      document.removeEventListener("mousemove", onMouseMove);
      tooltipEl?.remove();
      legendTip.remove();
      zoomRect.remove();
      resizeObserver.disconnect();
      chart.destroy();
    }
  };
}

// Floating card showing the value under the cursor on the nearest line (DOM only).
function updateTooltip(u: uPlot, el: HTMLElement | null, container: HTMLElement, result: CurveResult): void {
  if (!el) return;
  const idx = u.cursor.idx;
  const left = u.cursor.left;
  const top = u.cursor.top;
  const series = nearestSeries(u);
  if (idx == null || left == null || top == null || left < 0 || series === null) {
    el.hidden = true;
    return;
  }
  const xVal = u.data[0][idx] as number;
  const yVal = u.data[series][idx] as number;
  const def = SERIES[series - 1];
  el.innerHTML =
    `<span class="chart-tooltip-row"><span class="chart-tooltip-dot" style="background:${def.color}"></span>${scenarioLabels(result)[def.labelKey]}</span>` +
    `<span class="chart-tooltip-meta">${result.xValueLabel} ${formatCursorX(xVal, result)}</span>` +
    `<strong>${formatUsd(yVal)}</strong>`;
  el.hidden = false;
  const overRect = u.over.getBoundingClientRect();
  const contRect = container.getBoundingClientRect();
  const offX = overRect.left - contRect.left;
  const offY = overRect.top - contRect.top;
  let x = offX + left + 14;
  if (x + el.offsetWidth > container.clientWidth - 4) x = offX + left - el.offsetWidth - 14;
  el.style.left = `${Math.max(4, x)}px`;
  el.style.top = `${offY + top + 14}px`;
}

// Draw clicked annotation nodes: a constant-size marker + value label at each
// point's current screen position, skipping any outside the current zoom view.
function drawNodes(u: uPlot, nodes: Set<string>): void {
  if (nodes.size === 0) return;
  const dpr = window.devicePixelRatio || 1;
  const ctx = u.ctx;
  const xMin = u.scales.x.min ?? -Infinity;
  const xMax = u.scales.x.max ?? Infinity;
  const yMin = u.scales.y.min ?? -Infinity;
  const yMax = u.scales.y.max ?? Infinity;
  ctx.save();
  ctx.font = `${11 * dpr}px 'JetBrains Mono', ui-monospace, monospace`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  for (const key of nodes) {
    const sep = key.indexOf(":");
    const s = Number(key.slice(0, sep));
    const i = Number(key.slice(sep + 1));
    const xVal = u.data[0][i] as number | undefined;
    const yVal = u.data[s]?.[i] as number | undefined;
    if (xVal == null || yVal == null) continue;
    if (xVal < xMin || xVal > xMax || yVal < yMin || yVal > yMax) continue;
    const cx = u.valToPos(xVal, "x", true);
    const cy = u.valToPos(yVal, "y", true);
    const color = SERIES[s - 1].color;

    const text = formatUsd(yVal);
    const padX = 6 * dpr;
    const boxH = 20 * dpr;
    const boxW = ctx.measureText(text).width + padX * 2;
    let boxX = cx + 9 * dpr;
    let boxY = cy - boxH - 9 * dpr;
    if (boxX + boxW > u.bbox.left + u.bbox.width) boxX = cx - boxW - 9 * dpr;
    if (boxY < u.bbox.top) boxY = cy + 9 * dpr;
    ctx.fillStyle = "#2d2820";
    ctx.strokeStyle = color;
    ctx.lineWidth = dpr;
    ctx.beginPath();
    ctx.rect(boxX, boxY, boxW, boxH);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#f0eeeb";
    ctx.fillText(text, boxX + padX, boxY + boxH / 2);

    ctx.fillStyle = color;
    ctx.strokeStyle = "#0c0b0a";
    ctx.lineWidth = 2 * dpr;
    ctx.beginPath();
    ctx.arc(cx, cy, 4.5 * dpr, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  }
  ctx.restore();
}

function clampNum(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

// Lay the legend out as a grid via inline styles (uPlot's bundled CSS wins over our
// stylesheet for `display`, same cascade quirk as .u-select). The model-name labels
// are long, so pick the widest of three arrangements that fits the current width —
// re-run on resize so a narrow window stacks instead of overflowing:
//   3 cols: Turn | Stay/Warm | NeverCached/AlwaysCold  (marker under its baseline)
//   2 cols: Turn centered on top, then the two pairs
//   1 col:  everything stacked
function layoutLegend(legend: HTMLElement, avail: number): void {
  legend.style.display = "grid";
  legend.style.justifyContent = "center";
  legend.style.alignItems = "center";
  legend.style.columnGap = "20px";
  legend.style.rowGap = "5px";
  legend.style.fontSize = "10.5px";
  const tbody = legend.querySelector<HTMLElement>("tbody");
  if (tbody) tbody.style.display = "contents";
  const rows = Array.from(legend.querySelectorAll<HTMLElement>(".u-series"));
  rows.forEach((row) => {
    // Keep the marker, label, and the th::after colon on one line.
    const th = row.querySelector<HTMLElement>("th");
    if (th) th.style.whiteSpace = "nowrap";
  });

  type Arrangement = {
    cols: string;
    // [gridColumn, gridRow, justifySelf?] per series (DOM order: Turn, Stay, Warm, Cold, NoCache).
    cells: Array<[string, string, string?]>;
    // Groups of series indices whose value cells should line up.
    groups: number[][];
  };
  const ARRANGEMENTS: Arrangement[] = [
    { cols: "auto auto auto", cells: [["1", "1"], ["2", "1"], ["2", "2"], ["3", "2"], ["3", "1"]], groups: [[1, 2], [3, 4]] },
    { cols: "auto auto", cells: [["1 / span 2", "1", "center"], ["1", "2"], ["1", "3"], ["2", "3"], ["2", "2"]], groups: [[1, 2], [3, 4]] },
    { cols: "auto", cells: [["1", "1"], ["1", "2"], ["1", "3"], ["1", "4"], ["1", "5"]], groups: [] }
  ];

  const apply = (arrangement: Arrangement): void => {
    legend.style.gridTemplateColumns = arrangement.cols;
    rows.forEach((row, i) => {
      const th = row.querySelector<HTMLElement>("th");
      if (th) th.style.paddingRight = "0";
      const cell = arrangement.cells[i];
      if (!cell) return;
      row.style.gridColumn = cell[0];
      row.style.gridRow = cell[1];
      row.style.justifySelf = cell[2] ?? "";
      row.style.margin = "0";
    });
    // Pad each shorter label's cell (after its colon) up to the longest in its
    // group so the values line up (monospace → 1 char == 1ch).
    for (const group of arrangement.groups) {
      const lens = group.map((gi) => rows[gi]?.querySelector(".u-label")?.textContent?.length ?? 0);
      const max = Math.max(...lens);
      group.forEach((gi, k) => {
        const th = rows[gi]?.querySelector<HTMLElement>("th");
        if (th) th.style.paddingRight = `${max - lens[k]}ch`;
      });
    }
  };

  for (let i = 0; i < ARRANGEMENTS.length; i += 1) {
    apply(ARRANGEMENTS[i]);
    // Keep the first arrangement that fits the plot width (or the last, most compact).
    // The legend <table> shrink-wraps its content, so scrollWidth is that content width.
    if (i === ARRANGEMENTS.length - 1 || legend.scrollWidth <= avail + 1) break;
  }
}

// Shift [min,max] back inside [lo,hi] without changing its size (for panning).
function clampPan(min: number, max: number, lo: number, hi: number): [number, number] {
  const range = max - min;
  if (range >= hi - lo) return [lo, hi];
  if (min < lo) return [lo, lo + range];
  if (max > hi) return [hi - range, hi];
  return [min, max];
}

// Full data extent (x span and 0..maxCost) used to bound zoom-out and panning.
function dataBounds(result: CurveResult): { xMin: number; xMax: number; yMin: number; yMax: number } {
  const points = result.points;
  if (points.length === 0) return { xMin: 0, xMax: 1, yMin: 0, yMax: 1 };
  let yMax = 0;
  for (const p of points) {
    for (const def of SERIES) {
      const v = p[def.key] as number;
      if (v > yMax) yMax = v;
    }
  }
  return { xMin: points[0].x, xMax: points[points.length - 1].x, yMin: 0, yMax: (yMax || 1) * 1.05 };
}

// Series index (1-based) whose line is nearest the cursor, or null if the cursor
// isn't close to any line.
function nearestSeries(u: uPlot): number | null {
  const idx = u.cursor.idx;
  const top = u.cursor.top;
  if (idx == null || top == null || top < 0) return null;
  let best = Infinity;
  let selected: number | null = null;
  for (let s = 1; s < u.series.length; s += 1) {
    const value = u.data[s]?.[idx];
    if (value == null) continue;
    const pos = u.valToPos(value as number, "y");
    const dist = Math.abs(pos - top);
    if (dist < best) {
      best = dist;
      selected = s;
    }
  }
  return best <= 24 ? selected : null;
}

function chartWidth(container: HTMLElement): number {
  // clientWidth includes padding; subtract it so the canvas fits the content box
  // instead of overflowing the figure's border on the right.
  const style = getComputedStyle(container);
  const padX = (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0);
  return Math.max(240, (container.clientWidth || 800) - padX);
}

// Y-axis ticks: plain "$0" at the origin and compact "$1.2k"/"-$1.2k" for large
// magnitudes (positive or negative) so long horizons don't produce wide labels.
function formatAxisUsd(value: number): string {
  if (value === 0) return "$0";
  const sign = value < 0 ? "-" : "";
  const abs = Math.abs(value);
  if (abs >= 1000) return `${sign}$${(abs / 1000).toFixed(abs >= 10000 ? 0 : 1)}k`;
  return `${sign}${formatUsd(abs)}`;
}

function toData(result: CurveResult): uPlot.AlignedData {
  const xValues = result.points.map((point) => point.x);
  const series = SERIES.map((def) => result.points.map((point) => point[def.key]));
  return [xValues, ...series];
}

function drawTokenFills(u: uPlot, result: CurveResult): void {
  if (result.chartBasis !== "tokens") return;
  const xValues = u.data[0] as number[];
  if (xValues.length < 2) return;

  const ctx = u.ctx;
  const baseline = u.bbox.top + u.bbox.height;
  const xMin = u.scales.x.min ?? -Infinity;
  const xMax = u.scales.x.max ?? Infinity;

  ctx.save();
  ctx.beginPath();
  ctx.rect(u.bbox.left, u.bbox.top, u.bbox.width, u.bbox.height);
  ctx.clip();
  // The chart lines/grid are already drawn. Draw fills behind them, and draw the
  // lower-cost segment first so later higher-cost fills sit behind it.
  ctx.globalCompositeOperation = "destination-over";

  for (let index = 0; index < xValues.length - 1; index += 1) {
    const x1Value = xValues[index];
    const x2Value = xValues[index + 1];
    if (x2Value < xMin || x1Value > xMax) continue;
    const x1 = u.valToPos(x1Value, "x", true);
    const x2 = u.valToPos(x2Value, "x", true);
    const segments = SERIES.map((def, seriesIndex) => {
      const plottedSeriesIndex = seriesIndex + 1;
      if (u.series[plottedSeriesIndex].show === false) return null;
      const y1Value = u.data[plottedSeriesIndex]?.[index] as number | undefined;
      const y2Value = u.data[plottedSeriesIndex]?.[index + 1] as number | undefined;
      if (y1Value == null || y2Value == null) return null;
      return {
        average: (y1Value + y2Value) / 2,
        color: def.color,
        y1: u.valToPos(y1Value, "y", true),
        y2: u.valToPos(y2Value, "y", true)
      };
    })
      .filter((segment): segment is { average: number; color: string; y1: number; y2: number } => segment !== null)
      .sort((a, b) => a.average - b.average);

    for (const segment of segments) {
      ctx.fillStyle = rgba(segment.color, TOKEN_FILL_ALPHA);
      ctx.beginPath();
      ctx.moveTo(x1, baseline);
      ctx.lineTo(x1, segment.y1);
      ctx.lineTo(x2, segment.y2);
      ctx.lineTo(x2, baseline);
      ctx.closePath();
      ctx.fill();
    }
  }
  ctx.restore();
}

function drawBreakEven(u: uPlot, result: CurveResult): void {
  if (result.chartBasis === "tokens") {
    drawTokenWinRanges(u, result);
    return;
  }

  const breakEvenX = result.breakEvenX;
  if (breakEvenX === null || result.breakEvenLabel === null) return;

  const dpr = window.devicePixelRatio || 1;
  const ctx = u.ctx;
  const plotLeft = u.bbox.left;
  const top = u.bbox.top;
  const bottom = u.bbox.top + u.bbox.height;
  const barLabel = "break-even";

  ctx.save();

  // Corner badge (top-left of the plot, clear of the y-axis) reporting the value.
  ctx.font = `${11 * dpr}px 'JetBrains Mono', ui-monospace, monospace`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  const badgeText = `${barLabel.toUpperCase()}  ${result.breakEvenLabel}`;
  const badgePadX = 7 * dpr;
  const badgeH = 11 * dpr + 10 * dpr;
  const badgeW = ctx.measureText(badgeText).width + badgePadX * 2;
  const badgeX = plotLeft + 8 * dpr;
  const badgeY = top + 8 * dpr;
  ctx.fillStyle = "#2d2820";
  ctx.strokeStyle = "#5a5048";
  ctx.lineWidth = dpr;
  ctx.beginPath();
  ctx.rect(badgeX, badgeY, badgeW, badgeH);
  ctx.fill();
  ctx.stroke();
  ctx.fillStyle = BREAK_EVEN_STROKE;
  ctx.fillText(badgeText, badgeX + badgePadX, badgeY + badgeH / 2);

  // The dashed bar + node + inline label, only while the break-even x is in view.
  const xMin = u.scales.x.min ?? -Infinity;
  const xMax = u.scales.x.max ?? Infinity;
  if (breakEvenX >= xMin && breakEvenX <= xMax) {
    const point = result.points.find((candidate) => candidate.x === breakEvenX);
    const cx = u.valToPos(breakEvenX, "x", true);

    ctx.lineWidth = dpr;
    ctx.strokeStyle = BREAK_EVEN_STROKE;
    ctx.setLineDash([4 * dpr, 4 * dpr]);
    ctx.beginPath();
    ctx.moveTo(cx, top);
    ctx.lineTo(cx, bottom);
    ctx.stroke();
    ctx.setLineDash([]);

    if (point) {
      const cy = u.valToPos(point.switchWarmCumulative, "y", true);
      ctx.fillStyle = "#0c0b0a";
      ctx.lineWidth = 2 * dpr;
      ctx.beginPath();
      ctx.arc(cx, cy, 4 * dpr, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
  }

  ctx.restore();
}

function drawTokenWinRanges(u: uPlot, result: CurveResult): void {
  if (result.tokenWinRanges.length === 0) return;

  const dpr = window.devicePixelRatio || 1;
  const ctx = u.ctx;
  const left = u.bbox.left;
  const top = u.bbox.top;
  const bottom = u.bbox.top + u.bbox.height;
  const height = bottom - top;
  const xMin = u.scales.x.min ?? -Infinity;
  const xMax = u.scales.x.max ?? Infinity;

  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, u.bbox.width, height);
  ctx.clip();

  ctx.fillStyle = "rgba(103, 197, 135, 0.08)";
  ctx.strokeStyle = "rgba(103, 197, 135, 0.72)";
  ctx.lineWidth = dpr;
  for (const range of result.tokenWinRanges) {
    if (range.end < xMin || range.start > xMax) continue;
    const start = clampNum(range.start, xMin, xMax);
    const end = clampNum(range.end, xMin, xMax);
    const x1 = u.valToPos(start, "x", true);
    const x2 = u.valToPos(end, "x", true);
    ctx.fillRect(x1, top, Math.max(1 * dpr, x2 - x1), height);
    ctx.beginPath();
    ctx.moveTo(x1, top);
    ctx.lineTo(x1, bottom);
    ctx.moveTo(x2, top);
    ctx.lineTo(x2, bottom);
    ctx.stroke();
  }

  const label = result.tokenWinLabel;
  if (label) {
    ctx.font = `${11 * dpr}px 'JetBrains Mono', ui-monospace, monospace`;
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    const badgeText = `SWITCH WINS  ${label}`;
    const badgePadX = 7 * dpr;
    const badgeH = 11 * dpr + 10 * dpr;
    const maxBadgeW = u.bbox.width - 16 * dpr;
    const badgeW = Math.min(ctx.measureText(badgeText).width + badgePadX * 2, maxBadgeW);
    const badgeX = left + 8 * dpr;
    const badgeY = top + 8 * dpr;
    ctx.fillStyle = "#2d2820";
    ctx.strokeStyle = "#5a5048";
    ctx.lineWidth = dpr;
    ctx.beginPath();
    ctx.rect(badgeX, badgeY, badgeW, badgeH);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = BREAK_EVEN_STROKE;
    ctx.fillText(badgeText, badgeX + badgePadX, badgeY + badgeH / 2, badgeW - badgePadX * 2);
  }

  ctx.restore();
}

export function renderSummary(result: CurveResult): string {
  const first = result.points[0];
  const final = result.points[result.points.length - 1];
  const reference = result.chartBasis === "turns" ? first : final;
  const switchPenalty = reference.switchColdMarginal - reference.stayMarginal;
  const finalDelta = final.switchWarmCumulative - final.stayCumulative;
  const deltaHorizon =
    result.chartBasis === "turns"
      ? `${final.turn} turns`
      : `${formatTokens(final.tokenCount)} reusable tokens over ${final.turn} turns`;
  const cacheLabel = result.chartBasis === "turns" ? "First-Turn Expected Cache" : "Starting Expected Cache";
  const switchDeltaCopy =
    result.chartBasis === "turns"
      ? switchPenalty > 0
        ? "Candidate starts more expensive because its cache is cold."
        : "Candidate is cheaper immediately."
      : switchPenalty > 0
        ? "Switch Always Cold is more expensive than Stay Cached at the token-axis maximum."
        : "Switch Always Cold is cheaper than Stay Cached at the token-axis maximum.";
  const switchWinPanel =
    result.chartBasis === "turns"
      ? `
      <section class="metric-panel">
        <span>Break-Even Turn</span>
        <strong>${result.breakEvenLabel ?? "None"}</strong>
        <p>${
          result.breakEvenLabel
            ? "Switch Then Warm becomes cheaper by this turn."
            : "Current cached path remains cheaper in horizon."
        }</p>
      </section>`
      : result.tokenWinLabel
        ? `
      <section class="metric-panel">
        <span>Switch Wins Prefix Range</span>
        <strong>${result.tokenWinLabel}</strong>
        <p>${
          result.tokenWinAll
            ? "Switch Then Warm is cheaper across every starting prefix."
            : "Switch Then Warm is cheaper across this starting-prefix range."
        }</p>
      </section>`
        : "";
  return `
    <div class="summary-grid" aria-label="Scenario summary">
      <section class="metric-panel">
        <span>${result.chartBasis === "turns" ? "Switch Penalty Now" : "Cold-Switch Delta"}</span>
        <strong>${formatUsd(switchPenalty)}</strong>
        <p>${switchDeltaCopy}</p>
      </section>
      ${switchWinPanel}
      <section class="metric-panel">
        <span>Projected Delta</span>
        <strong>${formatUsd(finalDelta)}</strong>
        <p>Switch Then Warm minus Stay Cached at ${deltaHorizon}.</p>
      </section>
      <section class="metric-panel">
        <span>${cacheLabel}</span>
        <strong>${formatTokens(reference.currentCachedTokens)}</strong>
        <p>Probability-weighted cached tokens on the current model at the branch.</p>
      </section>
    </div>
  `;
}

function formatAxisX(value: number, result: CurveResult): string {
  return result.chartBasis === "turns" ? String(Math.round(value)) : formatTokens(value);
}

function formatCursorX(value: number, result: CurveResult): string {
  return result.chartBasis === "turns" ? String(Math.round(value)) : formatTokens(value);
}

function rgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  const value = Number.parseInt(clean, 16);
  const r = (value >> 16) & 255;
  const g = (value >> 8) & 255;
  const b = value & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

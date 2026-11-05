import { ParetoPlot } from "@mupt-ai/dari-pareto";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { BENCHMARKS, type Benchmark } from "../benchmarks/data";
import { accuracyTick, dollars } from "../benchmarks/format";
import { vendorName } from "../benchmarks/vendors";

/**
 * Which runs paint on top where points overlap: the chart draws them in the order given. Dari's
 * is last, over everything; just under it, the runs any headline compares against. The order is
 * the same on every benchmark, so switching never reshuffles the points and breaks their glide.
 */
const COMPARED = new Set(BENCHMARKS.map((b) => b.compareTo));
const layer = (b: Benchmark, id: string) => (id === b.dari ? 2 : COMPARED.has(id) ? 1 : 0);

/** How long points take to move to a new benchmark, in milliseconds. */
const MOVE = 750;

/**
 * The benchmark chart in one ink: every run gray, Dari's in green and the run its headline compares
 * against a hollow gray ring. It stays mounted across benchmarks so its points glide: a run in both
 * benchmarks (Dari's always is) moves to its new place, new runs fade in, labels wait until the
 * points land, and the frontier redraws.
 */
export function Plot({ benchmark }: { benchmark: Benchmark }) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [moving, setMoving] = useState(false);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    setMoving(true);
    const line = frame.current?.querySelector("polyline");
    if (line) {
      const length = line.getTotalLength();
      line.animate([{ strokeDasharray: `0 ${length}` }, { strokeDasharray: `${length} 0` }], {
        duration: MOVE,
        delay: MOVE * 0.35,
        easing: "cubic-bezier(0.3, 0.7, 0.2, 1)",
        fill: "backwards",
      });
    }
    const id = window.setTimeout(() => setMoving(false), MOVE);
    return () => window.clearTimeout(id);
  }, [benchmark.id]);

  // Dari's label gets the page's green underline, drawn as the bottom edge of its box: the dash
  // pattern skips the top and right sides and the left, leaving only the bottom. The chart
  // redraws the label on hover and when it moves, so this watches for it.
  useEffect(() => {
    const el = frame.current!;
    const tag = () =>
      el.querySelectorAll<SVGGElement>(".pareto-tooltip").forEach((g) => {
        const box = g.querySelector("rect");
        if (!box) return;
        const dari = g.querySelector("text")?.textContent?.startsWith("Dari") ?? false;
        const w = Number(box.getAttribute("width"));
        const h = Number(box.getAttribute("height"));
        box.style.stroke = dari ? "var(--mint)" : "";
        box.style.strokeDasharray = dari ? `0 ${w + h} ${w} ${h}` : "";
      });
    tag();
    const observer = new MutationObserver(tag);
    observer.observe(el, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["width", "height"] });
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const el = frame.current!;
    const measure = () => setWidth(Math.max(320, el.getBoundingClientRect().width));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const settings = benchmark.settings.filter((s) => s.costPerTask > 0).sort((a, c) => layer(benchmark, a.id) - layer(benchmark, c.id));
  const lowest = Math.min(...settings.map((s) => s.accuracy));
  return (
    <div ref={frame} className={`dc-plot${moving ? " is-moving" : ""}`}>
      <ParetoPlot
        title={`Accuracy against cost per task on ${benchmark.title}`}
        showTitle={false}
        showLegend={false}
        showPointLabels="none"
        showTooltip
        tooltipStyle="label"
        tooltipPlacement="auto"
        pinSelectedTooltip
        showGroups={false}
        selectedId={benchmark.dari}
        width={width}
        height={330}
        textScale={1.05}
        labelPlacement="auto"
        hoverRadius={32}
        points={settings.map((s) => ({
          id: s.id,
          label: s.label,
          ...(s.note ? { note: s.note } : {}),
          x: s.costPerTask,
          y: s.accuracy,
          ...(s.vendor === "dari" ? { color: "#8ee6bd" } : {}),
          // The setting the headline compares Dari with: the chart draws a coloured run off the
          // frontier as a ring, so this one is a hollow gray ring among the filled gray dots.
          ...(s.id === benchmark.compareTo ? { color: "#b9b9bd" } : {}),
          group: vendorName(s.vendor),
        }))}
        xAxis={{ label: "Cost per Task", objective: "minimize", scale: "log", nice: true, ticks: 6, format: (v) => dollars(v) }}
        yAxis={{
          label: "Accuracy",
          objective: "maximize",
          domain: [Math.max(0, Math.floor((lowest - 10) / 10) * 10), 100],
          nice: true,
          ticks: 5,
          format: accuracyTick,
        }}
      />
    </div>
  );
}

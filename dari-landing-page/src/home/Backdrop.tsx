import { useEffect, useRef } from "react";

/*
 * Behind the headline band: two treads of wide chevrons, thin lines close together, along the
 * band's top and bottom. The top one points and runs right, the bottom one left. Each is as tall as
 * the stretch of the right line beside it, from the band's rule to the gap round the install, so
 * the strip between them, with the headline and the install, is left calm; each fades from its
 * rule in toward that strip. A brighter stretch sweeps through both now and then, left to right,
 * like a boost pad. Narrow, where the band has no line, the treads run above and below its words.
 * Still when motion is reduced.
 */

/**
 * Chevrons' spacing, and their speed, in pixels a millisecond; the sweep's width, how long it
 * takes to cross, and how often it comes.
 */
const GAP = 16;
const SPEED = 0.025;
const SHEEN = 190;
const SWEEP = 4200;
const EVERY = 6700;
/** How far across a chevron reaches for its height: the same angle in either tread. */
const LEAN = 0.28;
/** How much of a tread, from its rule, stays at full strength before fading toward the middle. */
const HOLD = 0.3;

/** The band's size, and where the right line's gap round the install starts and ends. */
type Band = { w: number; h: number; gap: readonly [number, number] };

function treads({ w, h, gap }: Band) {
  const rows = [
    { top: 0, bottom: gap[0], way: 1 },
    { top: gap[1], bottom: h, way: -1 },
  ];
  let fade: CanvasGradient | undefined;
  return (ctx: CanvasRenderingContext2D, t: number) => {
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 1;
    // The sweep crosses the band from wholly off its left to wholly off its right, then waits.
    const sweep = ((t % EVERY) / SWEEP) * (w + 5 * SHEEN) - 2.5 * SHEEN;
    for (const { top, bottom, way } of rows) {
      const depth = (bottom - top) * LEAN;
      const middle = (top + bottom) / 2;
      const shift = ((t * SPEED) % GAP) * way;
      for (let x = -GAP - depth + shift; x < w + depth + GAP; x += GAP) {
        const tip = Math.round(x) + 0.5;
        const glow = Math.exp(-(((tip - sweep) / SHEEN) ** 2));
        ctx.strokeStyle = `rgb(237 237 237 / ${0.06 + 0.08 * glow})`;
        ctx.beginPath();
        ctx.moveTo(tip - depth * way, top);
        ctx.lineTo(tip, middle);
        ctx.lineTo(tip - depth * way, bottom);
        ctx.stroke();
      }
    }
    // Strong at each rule, gone by the calm strip.
    if (!fade) {
      const at = (y: number) => Math.min(1, Math.max(0, y / h));
      fade = ctx.createLinearGradient(0, 0, 0, h);
      fade.addColorStop(0, "#000");
      fade.addColorStop(at(gap[0] * HOLD), "#000");
      fade.addColorStop(at(gap[0]), "transparent");
      fade.addColorStop(at(gap[1]), "transparent");
      fade.addColorStop(at(h - (h - gap[1]) * HOLD), "#000");
      fade.addColorStop(1, "#000");
    }
    ctx.globalCompositeOperation = "destination-in";
    ctx.fillStyle = fade;
    ctx.fillRect(0, 0, w, h);
    ctx.globalCompositeOperation = "source-over";
  };
}

export function Backdrop() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!;
    const band = canvas.parentElement!;
    const ctx = canvas.getContext("2d")!;
    let paint: ReturnType<typeof treads> | undefined;
    let shown = true;
    let frame = 0;
    const start = () => {
      const box = canvas.getBoundingClientRect();
      // Hidden on narrow screens: nothing to draw until the band is wide enough to show it.
      if (!box.width || !box.height) {
        paint = undefined;
        return;
      }
      // Wide, the calm strip is the right line's gap round the install. Narrow, where the band has no
      // line and its words stack, it's the words, with two thirds of an agent chip's height clear
      // above the headline and below the chips.
      const install = band.querySelector(".dc-install")!.getBoundingClientRect();
      const narrow = window.matchMedia("(max-width: 999px)").matches;
      const clear = (band.querySelector(".dc-chip")!.getBoundingClientRect().height * 2) / 3;
      const first = narrow ? band.querySelector(".dc-left")!.getBoundingClientRect().top - clear : install.top - 24;
      const last = narrow ? band.querySelector(".dc-right")!.getBoundingClientRect().bottom + clear : install.bottom + 24;
      const gap = [first - box.top, last - box.top] as const;
      // The line leaves this stretch open itself, so the treads show through it (home.css).
      band.style.setProperty("--cut-top", `${gap[0]}px`);
      band.style.setProperty("--cut-bottom", `${gap[1]}px`);
      band.dataset.cut = "";
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.round(box.width * dpr);
      canvas.height = Math.round(box.height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      paint = treads({ w: box.width, h: box.height, gap });
      paint(ctx, 0);
    };
    const tick = (t: number) => {
      if (shown) paint?.(ctx, t);
      frame = requestAnimationFrame(tick);
    };
    const resize = new ResizeObserver(start);
    resize.observe(band);
    const seen = new IntersectionObserver(([entry]) => (shown = entry.isIntersecting));
    seen.observe(canvas);
    if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      seen.disconnect();
    };
  }, []);
  return <canvas ref={ref} className="dc-backdrop" aria-hidden="true" />;
}

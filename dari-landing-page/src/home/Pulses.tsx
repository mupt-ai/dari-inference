import { useEffect, useRef } from "react";
import { ROUTES, RUN } from "./Tanks";

/*
 * The page's lines as a route. Now and then a request comes down the right line from the top,
 * jumps the gap to the install's command (your agent), splits round both sides of its box and
 * meets again under it, jumps on down to the line, and at the lower rule is routed: either
 * straight down to the benchmark, or along the rule and down the left line to the facts. As it
 * sets off, the subscription tank in use glows and sends one through its pipes and down the wire
 * from their outlet into the rule above the open-source stack, then along the rule and down into
 * one of the two columns, in turn. The joints they pass light up. The wire is drawn here, as it
 * runs from the drawing to the rule wherever the layout puts them.
 */

type Pt = [number, number];
/** A pulse's two strokes: a faint tail behind a bright head. */
type Pulse = { tail: SVGPathElement; head: SVGPathElement };

/** Pixels per millisecond, the pause between requests, and the pulse's head and tail lengths. */
const SPEED = 0.55;
const REST = 2600;
const HEAD = 26;
const TAIL = 110;
const sleep = (ms: number) => new Promise((done) => window.setTimeout(done, ms));
const path = (pts: Pt[]) => `M${pts.map((p) => p.join(" ")).join("L")}`;
const length = (pts: Pt[]) => pts.slice(1).reduce((sum, [x, y], i) => sum + Math.hypot(x - pts[i][0], y - pts[i][1]), 0);

export function Pulses() {
  const svg = useRef<SVGSVGElement>(null);
  const link = useRef<SVGPathElement>(null);
  const strokes = useRef<SVGPathElement[]>([]);

  useEffect(() => {
    // The layer is positioned against the page root, so everything is measured from there too.
    const page = svg.current!.closest(".dc")!;
    let stopped = false;

    /** Where things are, in the page's own coordinates. */
    const measure = () => {
      const origin = page.getBoundingClientRect();
      const box = (selector: string) => {
        const r = page.querySelector(selector)!.getBoundingClientRect();
        return { top: r.top - origin.top, bottom: r.bottom - origin.top, left: r.left - origin.left, right: r.right - origin.left, x: r.left - origin.left + r.width / 2 };
      };
      svg.current!.setAttribute("width", String(origin.width));
      svg.current!.setAttribute("height", String(origin.height));
      // The tanks' drawing, from its own coordinates to the page's.
      const ctm = page.querySelector<SVGSVGElement>(".dc-tanks svg")!.getScreenCTM()!;
      const toPage = ([x, y]: readonly [number, number]): Pt => {
        const p = new DOMPoint(x, y).matrixTransform(ctm);
        return [p.x - origin.left, p.y - origin.top];
      };
      // A joint's lines are on its middle pixel, 6px in, so a line through it is centred 6.5px in.
      const joint = (at: string) => box(`.dc-next > .dc-joint[data-at="${at}"]`).left + 6.5;
      const next = box(".dc-next");
      const rule = next.top + 0.5;
      const routes = ROUTES.map((route) => route.map(toPage));
      const port = routes[0][routes[0].length - 1];
      return {
        // The right line runs down the middle of the right column, through the install.
        x: box(".dc-install").x + 0.5,
        hero: box(".dc-hero"),
        tee: box(".dc-tee").x,
        install: box(".dc-install"),
        command: box(".dc-command"),
        corner: parseFloat(getComputedStyle(page.querySelector(".dc-command")!).borderTopLeftRadius),
        // The two boxes the requests go round, and the rules under them their lines run down to.
        first: box(".dc-body .dc-box"),
        firstMid: box('.dc-body .dc-box > .dc-joint[data-at="out"]').left + 6.5,
        firstRule: box(".dc-proof").top + 0.5,
        oss: box(".dc-next .dc-box"),
        ossMid: box('.dc-next .dc-box > .dc-joint[data-at="out"]').left + 6.5,
        ossRule: box(".dc-close").top + 0.5,
        routes,
        // On from the outlet the way it leaves the drawing, down and to the left, into the rule.
        link: [port, [port[0] - (rule - port[1]) * RUN, rule]] as Pt[],
        rule,
        columns: [joint("oss"), joint("start")],
      };
    };

    const draw = () => {
      const g = measure();
      link.current!.setAttribute("d", path(g.link));
      return g;
    };
    const resize = new ResizeObserver(() => draw());
    resize.observe(page);
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return () => resize.disconnect();

    /** Glows the tank in use as it sends a request, and says which it is. */
    const send = () => {
      const tanks = page.querySelector<HTMLElement>(".dc-tanks")!;
      const tank = tanks.querySelector(`[data-tank="${tanks.dataset.active}"]`)!;
      tank.classList.remove("is-sending");
      void tanks.offsetWidth;
      tank.classList.add("is-sending");
      tank.addEventListener("animationend", () => tank.classList.remove("is-sending"), { once: true });
      return Number(tanks.dataset.active);
    };

    /** Lights a joint for a moment. */
    const flash = (selector: string) => {
      const joint = page.querySelector(selector);
      if (!joint) return;
      joint.classList.add("is-lit");
      window.setTimeout(() => joint.classList.remove("is-lit"), 500);
    };

    /**
     * Runs a pulse along a polyline once. Each joint given lights the moment the pulse's head
     * reaches it, `at` pixels along the path, not when the run (and its trailing tail) ends.
     */
    /**
     * With `fade`, the pulse fades out as its head runs between those two distances along the path.
     * With `size`, it's drawn that much shorter, and moves that much slower.
     */
    const travel = async (
      { tail, head }: Pulse,
      route: Pt[] | string,
      joints: { at: number; joint: string }[] = [],
      fade?: readonly [number, number],
      size = 1,
    ) => {
      const [speed, front, trail] = [SPEED * size, HEAD * size, TAIL * size];
      if (stopped) return;
      const d = typeof route === "string" ? route : path(route);
      tail.setAttribute("d", d);
      head.setAttribute("d", d);
      const total = tail.getTotalLength();
      const duration = (total + trail) / speed;
      // Both dashes start just before the path and end just past it, fronts together.
      const run = (el: SVGPathElement, dash: number) =>
        el.animate([{ strokeDashoffset: dash }, { strokeDashoffset: dash - total - trail }], { duration, easing: "linear" });
      tail.style.strokeDasharray = `${trail} ${total + trail}`;
      head.style.strokeDasharray = `${front} ${total + trail}`;
      const a = run(tail, trail);
      run(head, front);
      if (fade) {
        const at = (d: number) => Math.min(1, d / speed / duration);
        for (const el of [tail, head]) {
          const full = Number(getComputedStyle(el).opacity);
          el.animate([{ opacity: full }, { opacity: full, offset: at(fade[0]) }, { opacity: 0, offset: at(fade[1]) }, { opacity: 0 }], { duration });
        }
      }
      // The head's front moves at that speed from the start of the path.
      joints.forEach(({ at, joint }) => window.setTimeout(() => flash(joint), at / speed));
      await a.finished.catch(() => undefined);
      // Hidden again until the next run, so nothing is left on the line.
      tail.style.strokeDasharray = "0 1";
      head.style.strokeDasharray = "0 1";
    };

    // The request, its other half round the command, and the tank's.
    const [main, round, other, feed] = [0, 2, 4, 6].map((i) => ({ tail: strokes.current[i], head: strokes.current[i + 1] }));

    type Box = ReturnType<typeof measure>["first"];
    /**
     * From where a line meets a box's top edge, one way round the box, toward the side the line is
     * on, to the middle of its bottom edge; then down the line from there to the rule below.
     */
    const roundBox = (b: Box, x: number, mid: number, rule: number): Pt[] => {
      const [l, r, t, bottom] = [b.left + 0.5, b.right - 0.5, b.top + 0.5, b.bottom - 0.5];
      const side = x < mid ? l : r;
      return [[x, t], [side, t], [side, bottom], [mid, bottom], [mid, rule]];
    };

    const loop = async () => {
      let down = true;
      let column = 0;
      await sleep(1200);
      while (!stopped) {
        const g = draw();
        const bottom = g.hero.bottom - 0.5;
        // The tank glows a moment before both requests set off. Its one runs into the rule and
        // along it into one column, in turn.
        const tank = send();
        await sleep(450);
        const x = g.columns[column];
        const toRule: Pt[] = [...g.routes[tank], g.link[1], [x, g.rule]];
        if (window.matchMedia("(max-width: 999px)").matches) {
          // Narrow, there's no wire: the request fades out down the outlet as it narrows. It keeps the
          // size and pace it has against the drawing at its full width, 560px, however small it's drawn.
          const route = g.routes[tank];
          const drawn = page.querySelector(".dc-tanks svg")!.getBoundingClientRect().width;
          void travel(feed, route, [], [length(route.slice(0, -1)), length(route)], Math.min(1, drawn / 560));
        } else {
          // Into the open-source box's top edge, round it, and down the line under it.
          const ring = roundBox(g.oss, x, g.ossMid, g.ossRule);
          const route = [...toRule, ...ring];
          void travel(feed, route, [
            { at: length(toRule), joint: `.dc-next > .dc-joint[data-at="${column ? "start" : "oss"}"]` },
            { at: length([...toRule, ring[0]]), joint: `.dc-next > .dc-joint[data-at="${column ? "start-in" : "oss-in"}"]` },
            { at: length([...toRule, ...ring.slice(0, 4)]), joint: '.dc-next .dc-box > .dc-joint[data-at="out"]' },
            { at: length(route), joint: ".dc-close > .dc-joint" },
          ]);
        }
        column = 1 - column;
        // The top cross is partway down the first run, on the band's top rule; the bottom cross and
        // the tee are where their runs end.
        // Each leg sets off as the one before arrives, after the time it would take to cross the gap
        // between them, so the request seems to jump it.
        const first: Pt[] = [[g.x, 0], [g.x, g.install.top - 24]];
        void travel(main, first, [{ at: g.hero.top, joint: '.dc-cross[data-at="top"]' }]);
        await sleep((length(first) + g.command.top - first[1][1]) / SPEED);
        // Round the command's box on its border, one half each way, from top middle to bottom middle.
        const r = g.corner - 0.5;
        const [x0, x1, y0, y1] = [g.command.left + 0.5, g.command.right - 0.5, g.command.top + 0.5, g.command.bottom - 0.5];
        const half = (edge: number, side: 1 | -1) =>
          `M${g.x} ${y0}H${edge - side * r}A${r} ${r} 0 0 ${side > 0 ? 1 : 0} ${edge} ${y0 + r}V${y1 - r}A${r} ${r} 0 0 ${side > 0 ? 1 : 0} ${edge - side * r} ${y1}H${g.x}`;
        void travel(round, half(x1, 1));
        void travel(other, half(x0, -1));
        await sleep((2 * (x1 - r - g.x) + Math.PI * r + (y1 - y0 - 2 * r) + g.install.bottom + 24 - g.command.bottom) / SPEED);
        const second = bottom - (g.install.bottom + 24);
        await travel(main, [[g.x, g.install.bottom + 24], [g.x, bottom]], [{ at: second, joint: '.dc-cross[data-at="bottom"]' }]);
        // Down one line or the other onto the first box, round it, and down the line under it.
        if (!down) await travel(main, [[g.x, bottom], [g.tee, bottom]], [{ at: g.x - g.tee, joint: ".dc-tee" }]);
        const at = down ? g.x : g.tee;
        const ring = roundBox(g.first, at, g.firstMid, g.firstRule);
        const route: Pt[] = [[at, bottom], ...ring];
        await travel(main, route, [
          { at: length(route.slice(0, 2)), joint: `.dc-body > .dc-joint[data-at="${down ? "right" : "tee"}"]` },
          { at: length(route.slice(0, 5)), joint: '.dc-body .dc-box > .dc-joint[data-at="out"]' },
          { at: length(route), joint: ".dc-proof > .dc-joint" },
        ]);
        down = !down;
        await sleep(REST);
      }
    };
    void loop();
    return () => {
      stopped = true;
      resize.disconnect();
    };
  }, []);

  return (
    <svg ref={svg} className="dc-pulses" aria-hidden="true">
      <path ref={link} className="dc-link" />
      {[0, 1, 2, 3].flatMap(() => ["dc-pulse-tail", "dc-pulse-head"]).map((name, i) => (
        <path
          key={i}
          ref={(el) => {
            if (el) strokes.current[i] = el;
          }}
          className={i >= 6 ? `${name} dc-pulse-feed` : name}
        />
      ))}
    </svg>
  );
}

import { useEffect, useRef } from "react";
import { ROUTES, RUN } from "./Tanks";

/*
 * The page's lines as a route. Now and then a request comes down the right line from the top,
 * jumps the gap to the install's command (your agent), splits round both sides of its box and
 * meets again under it, and jumps on down the line to the band's lower rule. As it sets
 * off, the subscription tank in use glows and sends one through its pipes and down the wire from
 * their outlet into the rule above the open-source stack, then along the rule and down one of the
 * two columns, in turn, round the box of the stack and the facts, and down the same column's
 * line under it. The joints they pass light up. The wire is drawn here, as it runs from the drawing to the
 * rule wherever the layout puts them.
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
        install: box(".dc-install"),
        command: box(".dc-command"),
        corner: parseFloat(getComputedStyle(page.querySelector(".dc-command")!).borderTopLeftRadius),
        // The box the tanks' request goes round, and the rule its lines run down to.
        pair: box(".dc-next .dc-box"),
        lastRule: box(".dc-close").top + 0.5,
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

    const loop = async () => {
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
        let fed: Promise<void>;
        if (window.matchMedia("(max-width: 999px)").matches) {
          // Narrow, there's no wire: the request fades out down the outlet as it narrows. It keeps the
          // size and pace it has against the drawing at its full width, 560px, however small it's drawn.
          const route = g.routes[tank];
          const drawn = page.querySelector(".dc-tanks svg")!.getBoundingClientRect().width;
          fed = travel(feed, route, [], [length(route.slice(0, -1)), length(route)], Math.min(1, drawn / 560));
        } else {
          // Onto the box's top edge, round it by the side that column is nearer, back along its
          // bottom edge to the same column, and down that line to the last rule.
          const p = g.pair;
          const side = column ? p.right - 0.5 : p.left + 0.5;
          const [top, base] = [p.top + 0.5, p.bottom - 0.5];
          const legs: Pt[][] = [toRule, [[x, top]], [[side, top], [side, base], [x, base]], [[x, g.lastRule]]];
          const upTo = (n: number) => length(legs.slice(0, n).flat());
          const here = column ? "start" : "oss";
          fed = travel(feed, legs.flat(), [
            { at: upTo(1), joint: `.dc-next > .dc-joint[data-at="${here}"]` },
            { at: upTo(2), joint: `.dc-next > .dc-joint[data-at="${here}-in"]` },
            { at: upTo(3), joint: `.dc-next > .dc-joint[data-at="${here}-out"]` },
            { at: upTo(4), joint: `.dc-close > .dc-joint[data-at="${here}"]` },
          ]);
        }
        column = 1 - column;
        // The top cross is partway down the first run, on the band's top rule; the bottom one is
        // where the last run ends.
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
        // The tank's request has further to go: the next pair sets off once it has arrived.
        await fed;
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

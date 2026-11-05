import { useEffect, useRef } from "react";

/*
 * The page's lines as a route. Now and then a request comes down the right line from the top,
 * goes into the install (your agent), comes out under it, and at the lower rule is routed: either
 * straight down to the benchmark, or along the rule and down the left line to the facts. The
 * joints it passes light up.
 */

type Pt = [number, number];

/** Pixels per millisecond, the pause between requests, and the pulse's head and tail lengths. */
const SPEED = 0.55;
const REST = 2600;
const HEAD = 26;
const TAIL = 110;

const sleep = (ms: number) => new Promise((done) => window.setTimeout(done, ms));

export function Pulses() {
  const svg = useRef<SVGSVGElement>(null);
  const tail = useRef<SVGPathElement>(null);
  const head = useRef<SVGPathElement>(null);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    // The layer is positioned against the page root, so everything is measured from there too.
    const page = svg.current!.closest(".dc")!;
    let stopped = false;

    /** Where things are, in the page's own coordinates. */
    const measure = () => {
      const origin = page.getBoundingClientRect();
      const box = (selector: string) => {
        const r = page.querySelector(selector)!.getBoundingClientRect();
        return { top: r.top - origin.top, bottom: r.bottom - origin.top, x: r.left - origin.left + r.width / 2 };
      };
      svg.current!.setAttribute("width", String(origin.width));
      svg.current!.setAttribute("height", String(origin.height));
      const hero = box(".dc-hero");
      // The right line runs down the middle of the right column, through the install.
      const line = box(".dc-install");
      const tee = box(".dc-tee");
      return {
        x: line.x + 0.5,
        hero,
        tee: tee.x,
        install: box(".dc-install"),
        facts: box(".dc-facts"),
        proof: box(".dc-proof"),
      };
    };

    /** Runs a green dash once around the header's Get Started, as a request sets off. */
    const ring = () => {
      const button = page.querySelector(".dc-nav-cta");
      const edge = button?.querySelector("rect");
      if (!button || !edge) return;
      // Sized to the button as it is now, on its 1px border.
      const box = button.getBoundingClientRect();
      edge.setAttribute("width", String(box.width - 1));
      edge.setAttribute("height", String(box.height - 1));
      button.classList.remove("is-pulsing");
      void (button as HTMLElement).offsetWidth;
      button.classList.add("is-pulsing");
      button.addEventListener("animationend", () => button.classList.remove("is-pulsing"), { once: true });
    };

    /** Lights a joint for a moment. */
    const flash = (selector: string) => {
      const joint = page.querySelector(selector);
      if (!joint) return;
      joint.classList.add("is-lit");
      window.setTimeout(() => joint.classList.remove("is-lit"), 500);
    };

    /**
     * Runs the pulse along a polyline once. Each joint given lights the moment the pulse's head
     * reaches it, `at` pixels along the path, not when the run (and its trailing tail) ends.
     */
    const travel = async (pts: Pt[], joints: { at: number; joint: string }[] = []) => {
      if (stopped) return;
      const d = `M${pts.map((p) => p.join(" ")).join("L")}`;
      tail.current!.setAttribute("d", d);
      head.current!.setAttribute("d", d);
      const length = tail.current!.getTotalLength();
      const duration = (length + TAIL) / SPEED;
      // Both dashes start just before the path and end just past it, fronts together.
      const run = (el: SVGPathElement, dash: number) =>
        el.animate([{ strokeDashoffset: dash }, { strokeDashoffset: dash - length - TAIL }], { duration, easing: "linear" });
      tail.current!.style.strokeDasharray = `${TAIL} ${length + TAIL}`;
      head.current!.style.strokeDasharray = `${HEAD} ${length + TAIL}`;
      const a = run(tail.current!, TAIL);
      run(head.current!, HEAD);
      // The head's front moves at SPEED from the start of the path.
      joints.forEach(({ at, joint }) => window.setTimeout(() => flash(joint), at / SPEED));
      await a.finished.catch(() => undefined);
      // Hidden again until the next run, so nothing is left on the line.
      tail.current!.style.strokeDasharray = "0 1";
      head.current!.style.strokeDasharray = "0 1";
    };

    const loop = async () => {
      let down = true;
      await sleep(1200);
      while (!stopped) {
        const g = measure();
        const bottom = g.hero.bottom - 0.5;
        // Only where the lines are drawn (wide screens); otherwise the request has nowhere to go.
        if (getComputedStyle(svg.current!).display !== "none") ring();
        // The top cross is partway down the first run, on the band's top rule; the bottom cross and
        // the tee are where their runs end.
        await travel([[g.x, 0], [g.x, g.install.top - 24]], [{ at: g.hero.top, joint: '.dc-cross[data-at="top"]' }]);
        await sleep(260);
        const second = bottom - (g.install.bottom + 24);
        await travel([[g.x, g.install.bottom + 24], [g.x, bottom]], [{ at: second, joint: '.dc-cross[data-at="bottom"]' }]);
        if (down) {
          await travel([[g.x, bottom], [g.x, g.proof.top - 44]]);
        } else {
          await travel([[g.x, bottom], [g.tee, bottom]], [{ at: g.x - g.tee, joint: ".dc-tee" }]);
          await travel([[g.tee, bottom], [g.tee, g.facts.top - 44]]);
        }
        down = !down;
        await sleep(REST);
      }
    };
    void loop();
    return () => {
      stopped = true;
    };
  }, []);

  return (
    <svg ref={svg} className="dc-pulses" aria-hidden="true">
      <path ref={tail} className="dc-pulse-tail" />
      <path ref={head} className="dc-pulse-head" />
    </svg>
  );
}

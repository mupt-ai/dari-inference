import { type CSSProperties, useEffect, useRef } from "react";
import { CLAUDE_MARK, CODEX_MARK } from "./logos";

/*
 * Three subscriptions drawn as glass tanks on a plate, in engraved line work: hatched
 * liquid, a logo lying on each lid, and pipes from all three into one manifold. One tank at a time
 * is in use and slowly drains; when it runs low the next takes over and the low one, after a wait,
 * refills, as subscriptions reach their limits and reset. The manifold's outlet narrows to a wire
 * that leaves the plate for the rule below (Pulses.tsx), and each request it carries starts from
 * the tank in use.
 */

type Pt = readonly [number, number];

/**
 * World to screen: x runs down and right, y down and left, z up. It's an isometric view (seen from
 * 35° up) turned 5° off the corner, so the y axis, which the outlet and its wire follow, falls more
 * steeply. Lengths across the view are scaled by √1.5, as in an isometric drawing, so an upright
 * keeps its length.
 */
const TURN = (40 * Math.PI) / 180;
const LIFT = Math.asin(1 / Math.sqrt(3));
const SCALE = Math.sqrt(1.5);
const P = (x: number, y: number, z = 0): Pt => [
  SCALE * (x * Math.cos(TURN) - y * Math.sin(TURN)),
  SCALE * ((x * Math.sin(TURN) + y * Math.cos(TURN)) * Math.sin(LIFT) - z * Math.cos(LIFT)),
];
/** Toward the viewer. */
const VIEW = [Math.sin(TURN) * Math.cos(LIFT), Math.cos(TURN) * Math.cos(LIFT), Math.sin(LIFT)] as const;
/** How far the wire runs across for each pixel it falls, along the y axis. */
export const RUN = Math.tan(TURN) / Math.sin(LIFT);
const pts = (a: readonly Pt[]) => a.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
/**
 * A hexagon around (cx, cy) at height z. It turns with the view, so each tank (and the logo on its
 * lid) looks as it would in a true isometric view; only their arrangement turns.
 */
const hex = (cx: number, cy: number, r: number, z: number): Pt[] =>
  Array.from({ length: 6 }, (_, i) => {
    const a = (Math.PI / 3) * (i + 1) - TURN;
    return P(cx + r * Math.cos(a), cy + r * Math.sin(a), z);
  });
/** The sides facing the viewer, by index of their first corner. */
const FRONT = [0, 1, 5];
const side = (lo: Pt[], hi: Pt[], i: number): Pt[] => [lo[i], lo[(i + 1) % 6], hi[(i + 1) % 6], hi[i]];

/** Radii and heights: plinth, glass, cap, lid. */
const PLINTH = 76;
const PLINTH_H = 12;
const GLASS = 66;
const GLASS_H = 92;
const CAP = 72;
const CAP_H = 12;
const LID = 62;
const LID_H = 6;

/** Back to front, emptier as they come forward. */
const TANKS = [
  { x: -185, level: 0.8, logo: "codex" },
  { x: 0, level: 0.55, logo: "claude" },
  { x: 185, level: 0.25, logo: "claude" },
] as const;

/**
 * The tank in use drains at DRAIN a second, from the front back. At EMPTY the one behind it takes
 * over, and the empty one waits WAIT milliseconds, then refills at REFILL a second up to FULL.
 */
const FIRST = 2;
const DRAIN = 0.025;
const EMPTY = 0.08;
const WAIT = 5000;
const REFILL = 0.08;
const FULL = 0.85;

/** The manifold runs in front of the tanks; the outlet leaves its middle for the plate's edge. */
const PIPE_Z = 7;
const MANIFOLD_Y = 136;
const JOINT = 18;
const EDGE_Y = 185;
/** A pipe's width, the width inside its edges, and the outlet's wire at the plate's edge. */
const PIPE_W = 9;
const BORE_W = 7.4;
const WIRE_W = 1.2;

const PLATE = [P(-280, -100), P(290, -100), P(290, EDGE_Y), P(-280, EDGE_Y)];

/** The liquid's three front sides, up to a height above the tank's floor. */
const sides = (x: number, height: number) => {
  const floor = hex(x, 0, GLASS, PLINTH_H);
  const top = hex(x, 0, GLASS, PLINTH_H + height);
  return FRONT.map((i) => pts(side(floor, top, i)));
};
/** Its surface is the floor's outline raised to the height, so its hatching moves with it. */
const raise = (height: number) => `translate(0 ${-height})`;

function Tank({ x, level, logo, index }: (typeof TANKS)[number] & { index: number }) {
  const p0 = hex(x, 0, PLINTH, 0);
  const p1 = hex(x, 0, PLINTH, PLINTH_H);
  const g0 = hex(x, 0, GLASS, PLINTH_H);
  const gt = hex(x, 0, GLASS, PLINTH_H + GLASS_H);
  const c0 = hex(x, 0, CAP, PLINTH_H + GLASS_H);
  const c1 = hex(x, 0, CAP, PLINTH_H + GLASS_H + CAP_H);
  const c2 = hex(x, 0, LID, PLINTH_H + GLASS_H + CAP_H + LID_H);
  const [lx, ly] = P(x, 0, PLINTH_H + GLASS_H + CAP_H + LID_H);
  const height = level * GLASS_H;
  const liquid = (fill: boolean) => (
    <>
      {sides(x, height).map((points, i) => (
        <polygon key={i} points={points} data-liquid="side" className={fill ? "dc-t-liquid" : undefined} />
      ))}
      <polygon points={pts(g0)} transform={raise(height)} data-liquid="surface" className={fill ? "dc-t-surface" : undefined} />
    </>
  );
  return (
    <g data-tank={index}>
      {FRONT.map((i) => (
        <polygon key={`p${i}`} points={pts(side(p0, p1, i))} className="dc-t-plinth" />
      ))}
      <polygon points={pts(p1)} className="dc-t-top" />
      {[2, 3, 4].map((i) => (
        <line key={`b${i}`} x1={g0[i][0]} y1={g0[i][1]} x2={gt[i][0]} y2={gt[i][1]} className="dc-t-back" />
      ))}
      <polygon points={pts(g0)} className="dc-t-floor" />
      {/* The glass runs full height; the liquid, drawn over it, covers it up to the level. */}
      {FRONT.map((i) => (
        <polygon key={`g${i}`} points={pts(side(g0, gt, i))} className="dc-t-glass" />
      ))}
      {liquid(true)}
      {/* A faint glow in the liquid as the tank sends a request. */}
      <g className="dc-t-glow">{liquid(false)}</g>
      {FRONT.map((i) => (
        <polygon key={`c${i}`} points={pts(side(c0, c1, i))} className="dc-t-cap" />
      ))}
      <polygon points={pts(c1)} className="dc-t-top" />
      {c1.map((_, i) => (
        <polygon key={`h${i}`} points={pts([c1[i], c1[(i + 1) % 6], c2[(i + 1) % 6], c2[i]])} className="dc-t-chamfer" />
      ))}
      <polygon points={pts(c2)} className="dc-t-lid" />
      {/* The logo lies on the lid: its across runs along x, its down along y. */}
      <use href={`#dc-t-${logo}`} x={-12} y={-12} width={24} height={24} transform={`matrix(${0.866 * 1.5} ${0.5 * 1.5} ${-0.866 * 1.5} ${0.5 * 1.5} ${lx} ${ly})`} />
    </g>
  );
}

const line = (a: readonly Pt[]) => `M${a.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join("L")}`;
const unit = ([x, y]: Pt): Pt => [x / Math.hypot(x, y), y / Math.hypot(x, y)];

/** A point on the pipes' level, in the world. */
type Flat = readonly [number, number];

/**
 * A bend is mitred: its two pipes meet at a seam, a ring in the upright plane halfway between them.
 * Filled, the ring rounds off the bend's outer point; its half nearer the viewer shows across the
 * pipe. A pipe drawn w wide has radius w / 2 / √1.5 in the world.
 */
function mitre([a, b, c]: readonly Flat[], w: number) {
  const r = w / 2 / SCALE;
  const toward = ([x, y]: Flat): Flat => [(x - b[0]) / Math.hypot(x - b[0], y - b[1]), (y - b[1]) / Math.hypot(x - b[0], y - b[1])];
  const [u, v] = [toward(a), toward(c)];
  // Across the bend toward its inside, as far as the ring reaches that way.
  const reach = r / Math.sin(Math.acos(u[0] * v[0] + u[1] * v[1]) / 2);
  const inward: Flat = [(u[0] + v[0]) / Math.hypot(u[0] + v[0], u[1] + v[1]), (u[1] + v[1]) / Math.hypot(u[0] + v[0], u[1] + v[1])];
  const point = (t: number) => P(b[0] + inward[0] * reach * Math.cos(t), b[1] + inward[1] * reach * Math.cos(t), PIPE_Z + r * Math.sin(t));
  const near = Math.atan2(r * VIEW[2], reach * (inward[0] * VIEW[0] + inward[1] * VIEW[1]));
  const arc = (from: number, to: number, steps: number) => Array.from({ length: steps + 1 }, (_, i) => point(from + ((to - from) * i) / steps));
  return { ring: arc(0, 2 * Math.PI, 48), seam: arc(near - Math.PI / 2, near + Math.PI / 2, 24) };
}

/** A band from a to b, `from` wide at a and `to` wide at b. */
function taper(a: Pt, b: Pt, from: number, to: number): Pt[] {
  const [dx, dy] = unit([b[0] - a[0], b[1] - a[1]]);
  const n: Pt = [-dy, dx];
  const edge = (p: Pt, w: number, side: number): Pt => [p[0] + (n[0] * w * side) / 2, p[1] + (n[1] * w * side) / 2];
  return [edge(a, from, 1), edge(b, to, 1), edge(b, to, -1), edge(a, from, -1)];
}

const at = ([x, y]: Flat) => P(x, y, PIPE_Z);
const JUNCTION = at([JOINT, MANIFOLD_Y]);
const PORT = at([JOINT, EDGE_Y]);
/** The back and front tanks bend into the manifold; the middle one runs straight through. */
const tank = (i: number): Flat => [TANKS[i].x + JOINT, PLINTH - 6];
const corner = (i: number): Flat => [TANKS[i].x + JOINT, MANIFOLD_Y];
const BENDS: readonly (readonly Flat[])[] = [0, 2].map((i) => [tank(i), corner(i), [JOINT, MANIFOLD_Y]]);
const MIDDLE: readonly Flat[] = [tank(1), [JOINT, MANIFOLD_Y]];
const PIPES = [...BENDS, MIDDLE].map((path) => path.map(at));
const EDGES = BENDS.map((bend) => mitre(bend, PIPE_W));
const BORES = BENDS.map((bend) => mitre(bend, BORE_W));

/** Each tank's way to the outlet, in the drawing's coordinates, for a request to travel. */
export const ROUTES: readonly (readonly Pt[])[] = [PIPES[0], PIPES[2], PIPES[1]].map((path) => [...path, PORT]);

function Pipes() {
  return (
    <>
      {PIPES.map((path, i) => (
        <path key={`e${i}`} d={line(path)} className="dc-t-pipe-edge" />
      ))}
      {EDGES.map(({ ring }, i) => (
        <polygon key={`r${i}`} points={pts(ring)} className="dc-t-pipe-edge-fill" />
      ))}
      <polygon points={pts(taper(JUNCTION, PORT, PIPE_W, WIRE_W))} className="dc-t-outlet-edge" />
      {PIPES.map((path, i) => (
        <path key={`b${i}`} d={line(path)} className="dc-t-pipe" />
      ))}
      {BORES.map(({ ring }, i) => (
        <polygon key={`r${i}`} points={pts(ring)} className="dc-t-pipe-fill" />
      ))}
      <polygon points={pts(taper(JUNCTION, PORT, BORE_W, 0))} className="dc-t-outlet" />
      {EDGES.map(({ seam }, i) => (
        <path key={`s${i}`} d={line(seam)} className="dc-t-seam" />
      ))}
    </>
  );
}

/** Where the drawing's corners fall, for its viewBox. */
const EXTENT = (() => {
  const all: Pt[] = [...PLATE, ...TANKS.flatMap((t) => hex(t.x, 0, CAP, PLINTH_H + GLASS_H + CAP_H + LID_H))];
  const xs = all.map((p) => p[0]);
  const ys = all.map((p) => p[1]);
  const pad = 6;
  return [Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) - Math.min(...xs) + pad * 2, Math.max(...ys) - Math.min(...ys) + pad * 2];
})();

/**
 * Where the drawing sits, for home.css: its left edge moves --lean times its width, plus the run of
 * the wire's fall below it, from the centre, so the wire meets the rule there.
 */
const LEAN = (() => {
  const [x, y, w, h] = EXTENT;
  return ((y + h - PORT[1]) * RUN - (PORT[0] - x)) / w;
})();

export function Tanks() {
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const el = root.current!;
    const svg = el.querySelector("svg")!;
    const parts = TANKS.map((_, i) => ({
      sides: [...el.querySelectorAll(`[data-tank="${i}"] [data-liquid="side"]`)],
      surfaces: [...el.querySelectorAll(`[data-tank="${i}"] [data-liquid="surface"]`)],
    }));
    const levels: number[] = TANKS.map((t) => t.level);
    const drawn: number[] = TANKS.map((t) => t.level * GLASS_H);
    /** When each empty tank starts to refill. */
    const refill: (number | undefined)[] = TANKS.map(() => undefined);
    let active = FIRST;
    let last = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const seconds = Math.min(now - last, 100) / 1000;
      last = now;
      levels[active] -= DRAIN * seconds;
      if (levels[active] <= EMPTY) {
        levels[active] = EMPTY;
        refill[active] = now + WAIT;
        active = (active + TANKS.length - 1) % TANKS.length;
        refill[active] = undefined;
        el.dataset.active = String(active);
      }
      // Levels move in whole screen pixels, so the liquid's edges step cleanly instead of
      // shimmering between pixels.
      const pixel = 1 / (svg.getScreenCTM()!.d * window.devicePixelRatio);
      TANKS.forEach((t, i) => {
        const start = refill[i];
        if (start !== undefined && now >= start) {
          levels[i] = Math.min(FULL, levels[i] + REFILL * seconds);
          if (levels[i] === FULL) refill[i] = undefined;
        }
        const height = Math.round((levels[i] * GLASS_H) / pixel) * pixel;
        if (height === drawn[i]) return;
        drawn[i] = height;
        const shape = sides(t.x, height);
        parts[i].sides.forEach((polygon, k) => polygon.setAttribute("points", shape[k % shape.length]));
        parts[i].surfaces.forEach((polygon) => polygon.setAttribute("transform", raise(height)));
      });
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  return (
    <div ref={root} className="dc-tanks" data-active={FIRST} style={{ "--lean": LEAN, "--run": RUN } as CSSProperties}>
      <svg viewBox={EXTENT.map((v) => v.toFixed(1)).join(" ")} role="img" aria-label="Three subscriptions as tanks, used one at a time and refilled as they reset, piped into one outlet">
        <defs>
          <linearGradient id="dc-t-cx" gradientUnits="userSpaceOnUse" x1="12" x2="12" y1="3" y2="21">
            <stop stopColor="#B1A7FF" />
            <stop offset=".5" stopColor="#7A9DFF" />
            <stop offset="1" stopColor="#3941FF" />
          </linearGradient>
          {/* The outlet's edges fade from the pipes' to the page's lines as it narrows to the wire. */}
          <linearGradient id="dc-t-fade" gradientUnits="userSpaceOnUse" x1={JUNCTION[0]} y1={JUNCTION[1]} x2={PORT[0]} y2={PORT[1]}>
            <stop className="dc-t-fade-pipe" />
            <stop offset="1" className="dc-t-fade-wire" />
          </linearGradient>
          <symbol id="dc-t-claude" viewBox="0 0 24 24">
            <path fill="#D97757" d={CLAUDE_MARK} />
          </symbol>
          <symbol id="dc-t-codex" viewBox="0 0 24 24">
            <path fill="url(#dc-t-cx)" fillRule="evenodd" d={CODEX_MARK} />
          </symbol>
          <pattern id="dc-t-liq" width="4.5" height="4.5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="4.5" height="4.5" className="dc-t-ground" />
            <line x1="0" y1="0" x2="0" y2="4.5" className="dc-t-hatch-mint" />
          </pattern>
          <pattern id="dc-t-surf" width="3.5" height="3.5" patternUnits="userSpaceOnUse" patternTransform="rotate(-30)">
            <rect width="3.5" height="3.5" className="dc-t-ground" />
            <line x1="0" y1="0" x2="0" y2="3.5" className="dc-t-hatch-mint-faint" />
          </pattern>
          <pattern id="dc-t-cap" width="3" height="3" patternUnits="userSpaceOnUse" patternTransform="rotate(60)">
            <rect width="3" height="3" className="dc-t-ground" />
            <line x1="0" y1="0" x2="0" y2="3" className="dc-t-hatch" />
          </pattern>
          <pattern id="dc-t-plinth" width="2.5" height="2.5" patternUnits="userSpaceOnUse" patternTransform="rotate(-60)">
            <rect width="2.5" height="2.5" className="dc-t-ground" />
            <line x1="0" y1="0" x2="0" y2="2.5" className="dc-t-hatch" />
          </pattern>
          <pattern id="dc-t-lid" width="3" height="3" patternUnits="userSpaceOnUse">
            <rect width="3" height="3" className="dc-t-ground" />
            <path d="M0 0L3 3M3 0L0 3" className="dc-t-hatch-faint" />
          </pattern>
          <pattern id="dc-t-glass" width="5" height="5" patternUnits="userSpaceOnUse">
            <circle cx="1" cy="1" r=".45" className="dc-t-dot" />
          </pattern>
          <pattern id="dc-t-plate" width="7" height="7" patternUnits="userSpaceOnUse">
            <circle cx="1.5" cy="1.5" r=".5" className="dc-t-dot-faint" />
          </pattern>
        </defs>
        <polygon points={pts(PLATE)} className="dc-t-plate" />
        {TANKS.map((t, i) => (
          <Tank key={t.x} {...t} index={i} />
        ))}
        <Pipes />
      </svg>
    </div>
  );
}

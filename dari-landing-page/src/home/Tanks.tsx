import { CLAUDE_MARK, CODEX_MARK } from "./logos";

/*
 * Three subscriptions drawn as glass tanks on an isometric plate, in engraved line work: hatched
 * liquid to each one's level (fuller at the back), a logo lying on each lid, and pipes from all
 * three into one manifold. Its outlet leaves the plate toward the page's centre, where the page's
 * lines take it down to the rule below (Pulses.tsx), and a request travels it now and then.
 */

type Pt = readonly [number, number];

/** World to screen, isometric: x runs down and right, y down and left, z up. */
const P = (x: number, y: number, z = 0): Pt => [(x - y) * 0.866, (x + y) * 0.5 - z];
const pts = (a: readonly Pt[]) => a.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
/** A hexagon around (cx, cy) at height z. */
const hex = (cx: number, cy: number, r: number, z: number): Pt[] =>
  Array.from({ length: 6 }, (_, i) => {
    const a = ((60 * i + 15) * Math.PI) / 180;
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

/** The manifold runs in front of the tanks; the outlet leaves its middle for the plate's edge. */
const PIPE_Z = 7;
const MANIFOLD_Y = 136;
const JOINT = 18;
const EDGE_Y = 185;

/** Each tank's way to the outlet, in the drawing's coordinates, for the pulse to travel. */
export const ROUTES: readonly (readonly Pt[])[] = TANKS.map((t) => [
  P(t.x + JOINT, PLINTH - 6, PIPE_Z),
  P(t.x + JOINT, MANIFOLD_Y, PIPE_Z),
  P(JOINT, MANIFOLD_Y, PIPE_Z),
  P(JOINT, EDGE_Y, PIPE_Z),
]);

const PLATE = [P(-280, -100), P(290, -100), P(290, EDGE_Y), P(-280, EDGE_Y)];

function Tank({ x, level, logo }: (typeof TANKS)[number]) {
  const p0 = hex(x, 0, PLINTH, 0);
  const p1 = hex(x, 0, PLINTH, PLINTH_H);
  const g0 = hex(x, 0, GLASS, PLINTH_H);
  const gl = hex(x, 0, GLASS, PLINTH_H + level * GLASS_H);
  const gt = hex(x, 0, GLASS, PLINTH_H + GLASS_H);
  const c0 = hex(x, 0, CAP, PLINTH_H + GLASS_H);
  const c1 = hex(x, 0, CAP, PLINTH_H + GLASS_H + CAP_H);
  const c2 = hex(x, 0, LID, PLINTH_H + GLASS_H + CAP_H + LID_H);
  const [lx, ly] = P(x, 0, PLINTH_H + GLASS_H + CAP_H + LID_H);
  return (
    <g>
      {FRONT.map((i) => (
        <polygon key={`p${i}`} points={pts(side(p0, p1, i))} className="dc-t-plinth" />
      ))}
      <polygon points={pts(p1)} className="dc-t-top" />
      {[2, 3, 4].map((i) => (
        <line key={`b${i}`} x1={g0[i][0]} y1={g0[i][1]} x2={gt[i][0]} y2={gt[i][1]} className="dc-t-back" />
      ))}
      <polygon points={pts(g0)} className="dc-t-floor" />
      {FRONT.map((i) => (
        <polygon key={`l${i}`} points={pts(side(g0, gl, i))} className="dc-t-liquid" />
      ))}
      <polygon points={pts(gl)} className="dc-t-surface" />
      {FRONT.map((i) => (
        <polygon key={`g${i}`} points={pts(side(gl, gt, i))} className="dc-t-glass" />
      ))}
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

/** A pipe: an edge, and the page's colour inside it. */
function Pipe({ path }: { path: readonly Pt[] }) {
  return (
    <>
      <path d={line(path)} className="dc-t-pipe-edge" />
      <path d={line(path)} className="dc-t-pipe" />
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

export function Tanks() {
  const manifold = [P(TANKS[0].x + JOINT, MANIFOLD_Y, PIPE_Z), P(TANKS[2].x + JOINT, MANIFOLD_Y, PIPE_Z)];
  const outlet = [P(JOINT, MANIFOLD_Y, PIPE_Z), P(JOINT, EDGE_Y, PIPE_Z)];
  return (
    <div className="dc-tanks">
      <svg viewBox={EXTENT.map((v) => v.toFixed(1)).join(" ")} role="img" aria-label="Three subscriptions as tanks, emptier toward the front, piped into one outlet">
        <defs>
          <linearGradient id="dc-t-cx" gradientUnits="userSpaceOnUse" x1="12" x2="12" y1="3" y2="21">
            <stop stopColor="#B1A7FF" />
            <stop offset=".5" stopColor="#7A9DFF" />
            <stop offset="1" stopColor="#3941FF" />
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
        {TANKS.map((t) => (
          <Tank key={t.x} {...t} />
        ))}
        {TANKS.map((t) => (
          <Pipe key={t.x} path={[P(t.x + JOINT, PLINTH - 6, PIPE_Z), P(t.x + JOINT, MANIFOLD_Y, PIPE_Z)]} />
        ))}
        <Pipe path={manifold} />
        <Pipe path={outlet} />
        {TANKS.map((t) => {
          const [x, y] = P(t.x + JOINT, MANIFOLD_Y, PIPE_Z);
          return <ellipse key={t.x} cx={x} cy={y} rx={6} ry={4} className="dc-t-joint" />;
        })}
      </svg>
    </div>
  );
}

# Charting Library Survey — Cache Cost Curve Tool

Survey date: 2026-06. Goal: pick a charting package to replace the hand-rolled SVG
chart in `src/chart.ts`, adding interactivity we currently lack (zoom/pan, hover
tooltips/crosshair, legend toggling, proper responsive scaling, smooth curves) while
keeping our domain-specific annotations (the break-even marker).

## Constraints that decide this

1. **Two render contexts share `chart.ts`:**
   - The full explorer (`src/main.ts`, normal DOM) — wants the rich interactivity.
   - The embeddable Web Component (`src/widget.ts`, **Shadow DOM** via `attachShadow`,
     currently ~5 KB gzipped). Shadow DOM compatibility + small bundle are hard constraints here.
2. **Vanilla TypeScript + Vite + Bun** — no React/Vue, so React-only libs (Recharts, Visx,
   Nivo) are out.
3. **Dark theme + custom accent colors**, and a **custom vertical "break-even" annotation**.
4. Tree-shaking works (Vite/Rollup), so modular libraries pay off.

The Shadow DOM requirement is the single biggest differentiator: SVG/DOM libraries that
inject styles into `document.head` render broken inside a shadow root, and DOM tooltips
that attach to `document.body` escape the shadow boundary. Canvas libraries and libraries
that take an explicit container element avoid this.

## Scorecard

| Library | Size (gz) | Render | Shadow DOM | Built-in zoom / tooltip / legend / annotations | License | Verdict |
|---|---|---|---|---|---|---|
| **uPlot** | **~15 KB** | Canvas | Clean — no head injection, explicit target el | zoom ✓ · crosshair ✓ · legend-toggle ✓ · annotation = draw hook (manual) | MIT | **Lead pick** |
| **Chart.js** + zoom + annotation | ~30–45 KB | Canvas | Good — resize bug fixed years ago | zoom (plugin) · tooltip ✓ · legend ✓ · annotation (first-party plugin) | MIT | **Strong alt** |
| **Apache ECharts** (tree-shaken) | ~120–170 KB | Canvas/SVG | Workable — needs `tooltip.appendTo` fix, v5.5+ | all declarative: dataZoom · axisPointer · legend · markLine | Apache-2.0 | If widget weight is OK |
| **D3 + d3-zoom** (modular) | ~15–30 KB | SVG | Cleanest — selection binds to any node | nothing built-in; build it all yourself | ISC | Power option |
| **Observable Plot** | ~110–120 KB | SVG | OK, but injects a `<style>` to head (must relocate) | tooltip/crosshair ✓ · zoom ✗ (add d3-zoom) · legend-toggle ✗ | ISC | Weak fit |
| **ApexCharts** | ~131 KB | SVG | **Broken** — injects global CSS, open shadow bugs | zoom ✓ · tooltip ✓ · annotations ✓ | MIT | **Rule out** |
| **Highcharts** | moderate | SVG | OK | everything built-in | **Commercial** | **Rule out (license)** |
| **Plotly.js** | ~365 KB–1.4 MB | SVG/WebGL | **Incompatible** (issue #1433) | everything built-in | MIT | **Rule out** |

## Detail on the contenders

### uPlot — lead pick
- v1.6.32, MIT, ~386k weekly downloads. Single maintainer but mature/stable; tiny codebase.
- **~15 KB gz** JS + ~1 KB CSS. Closest to our widget budget (~3× current vs 6–30× for others).
- Canvas. Constructor takes an explicit target element (`new uPlot(opts, data, el)`), injects
  **no styles into `document.head`**, and keeps legend/cursor/tooltip as DOM children of our
  container — so it drops into a shadow root with zero workarounds (import `uplot.css` as an
  adopted stylesheet on the shadow root).
- Built-in: drag-zoom + wheel-zoom (hook), crosshair cursor, live-value legend, click-to-toggle
  series, smooth splines (`uPlot.paths.spline()`).
- We write ourselves (small): a `ResizeObserver` → `u.setSize()`, a box tooltip (~30-line plugin,
  official demo exists), and the **break-even line in a `hooks.draw` using `u.valToPos()`**.
- Cons: annotations/tooltip are imperative canvas code, not declarative config; docs are
  demo-driven; single-maintainer bus factor (offset by MIT + small forkable code).

### Chart.js (+ chartjs-plugin-zoom + chartjs-plugin-annotation) — strong alternative
- Chart.js v4.5.1, MIT, ~2.4M weekly downloads; both plugins first-party (chartjs org), MIT.
- Tree-shaken line build ~22–25 KB gz; ~30–45 KB with zoom + annotation plugins.
- Canvas → no global-CSS-into-shadow problem. The old "doesn't resize in shadow DOM" bug
  (#5763) was fixed; create the chart in `connectedCallback` inside a relatively-positioned
  wrapper div. Used in web components routinely.
- Built-in tooltips, legend toggle, smooth (`tension`), responsive. `chartjs-plugin-zoom` gives
  wheel/drag zoom + pan (omit hammerjs if you don't need touch). `chartjs-plugin-annotation`
  gives the break-even marker as a declarative `line` annotation with a label.
- Cons: ~6–9× our widget bundle; one stray `import 'chart.js/auto'` silently kills tree-shaking;
  keep three deps version-aligned; theming is via JS config, not CSS variables.

### Apache ECharts — richest, but heavy
- v6.1.0, Apache-2.0, ~3.66M weekly downloads, very active.
- Genuinely tree-shakeable via `echarts/core` (import LineChart + Grid/Tooltip/Legend/MarkLine/
  DataZoom + one renderer), but a line-only build is still **~120–170 KB gz** — an order of
  magnitude over the widget budget.
- Delivers our entire wishlist declaratively with near-zero glue: `dataZoom` (zoom/pan),
  `tooltip` + `axisPointer` (crosshair), `legend` (toggle), `series.smooth`, and **`markLine`**
  for the break-even line (exactly our use case). Best TS types of the bunch.
- Shadow DOM works but is a known sharp edge: the DOM tooltip needs **`tooltip.appendTo`**
  (v5.5+) to stay scoped, and you must drive sizing with a `ResizeObserver` (it warns "Can't get
  DOM width or height" on a zero-size shadow container). SVG renderer is often friendlier in
  shadow roots.
- Best choice **if** we de-prioritize the embeddable widget's size (or lazy-load ECharts only
  in the full tool and keep a lighter path for the widget).

### D3 + d3-zoom — maximum control
- d3 v7.9 / d3-zoom v3, ISC. Import sub-modules only (`d3-scale`, `d3-shape`, `d3-axis`,
  `d3-selection`, `d3-zoom`) → ~15–30 KB gz. (Never import the full `d3` meta-package.)
- Cleanest Shadow DOM story — selections bind to any node, no document assumptions.
- But everything (tooltips, crosshair, legend toggle, annotations, resize) is hand-built. It's the
  natural evolution of our current hand-rolled SVG, just with real scales/axes/zoom. Choose only
  if we want full control and will invest the interaction-code time — otherwise uPlot gives most of
  this for free at a similar size.

### Ruled out
- **ApexCharts:** SVG + injects CSS into `document.head`, plus open Shadow DOM bugs
  (`getBoundingClientRect` failure #3040, tooltip mispositioning #3237) and no tree-shaking
  (~131 KB gz floor). Good for normal dashboards, wrong for a shadow-DOM widget.
- **Highcharts:** capability is excellent and it does everything built-in, but it's **commercial** —
  an embeddable/redistributed widget falls under paid OEM/redistribution licensing. Rule out on
  business terms, not tech.
- **Plotly.js:** ~365 KB–1.4 MB gz and **documented native Shadow DOM incompatibility**
  (#1433, hover-flicker #5277). Two independent disqualifiers.

## Recommendation

**Primary: uPlot.** It's the only option that satisfies both hard constraints (small bundle +
clean Shadow DOM) while still handing us most of the missing interactivity (zoom, crosshair,
toggleable legend, smooth curves) out of the box. The trade is writing a small tooltip plugin and
drawing the break-even marker in a canvas `draw` hook — far less work than D3, and worth it to
keep the embeddable widget lean.

**If we'd rather configure than write canvas glue: Chart.js + zoom + annotation plugins.** More
batteries-included and declarative, canvas keeps Shadow DOM happy, at ~2–3× uPlot's bundle.

**If the embeddable widget's size stops mattering (or it gets its own lighter path) and we want
the richest declarative features with the least code: ECharts** — `markLine` + `dataZoom` +
`axisPointer` map 1:1 onto our wishlist.

### Suggested next step before committing
Spike uPlot in `chart.ts` behind the existing render interface: port the 5 series + axes, add the
break-even `draw` hook and a tooltip, mount it in both `main.ts` and the `widget.ts` shadow root,
then run `vite build` to confirm the real gzipped size in each bundle. That validates the Shadow
DOM path and the actual byte cost on our import set before we migrate fully.

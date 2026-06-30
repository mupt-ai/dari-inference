import uPlotCss from "uplot/dist/uPlot.min.css?inline";

import { createCurveChart, renderSummary, type CurveChart } from "./chart";
import { calculateScenario, DEFAULT_SCENARIO } from "./core/calculator";
import type { ScenarioInput } from "./core/types";

class DariCacheCostCurveElement extends HTMLElement {
  static observedAttributes = [
    "current-model",
    "candidate-model",
    "current-cached-prefix-tokens",
    "current-new-input-tokens",
    "current-output-tokens",
    "current-assistant-tokens",
    "candidate-cached-prefix-tokens",
    "candidate-new-input-tokens",
    "candidate-output-tokens",
    "candidate-assistant-tokens",
    "turns",
    "token-axis-max",
    "chart-basis",
    "current-hit-rate",
    "candidate-hit-rate",
    "config-url"
  ];

  private shadow: ShadowRoot;
  private chart: CurveChart | null = null;

  constructor() {
    super();
    this.shadow = this.attachShadow({ mode: "open" });
  }

  connectedCallback(): void {
    void this.render();
  }

  attributeChangedCallback(): void {
    if (this.isConnected) void this.render();
  }

  disconnectedCallback(): void {
    this.chart?.destroy();
    this.chart = null;
  }

  private async render(): Promise<void> {
    const scenario = await this.scenario();
    const result = calculateScenario(scenario);
    this.chart?.destroy();
    this.chart = null;
    this.shadow.innerHTML = `
      <style>${uPlotCss}${widgetStyles()}</style>
      <article class="widget">
        <header>
          <div>
            <p>Cache Cost Curve</p>
            <h2>${result.currentModel.label} vs ${result.candidateModel.label}</h2>
          </div>
          <span>${scenario.chartBasis === "turns" ? `${scenario.turns} Turns` : `${scenario.tokenAxisMax} Tokens`}</span>
        </header>
        ${renderSummary(result)}
        <figure class="curve-figure" id="widget-chart" data-basis="${scenario.chartBasis}"></figure>
      </article>
    `;
    const container = this.shadow.getElementById("widget-chart");
    if (container) this.chart = createCurveChart(container, result);
  }

  private async scenario(): Promise<ScenarioInput> {
    const configUrl = this.getAttribute("config-url");
    if (configUrl) {
      const response = await fetch(configUrl);
      return { ...DEFAULT_SCENARIO, ...(await response.json()) };
    }
    return {
      ...DEFAULT_SCENARIO,
      currentModelId: this.getAttribute("current-model") ?? DEFAULT_SCENARIO.currentModelId,
      candidateModelId: this.getAttribute("candidate-model") ?? DEFAULT_SCENARIO.candidateModelId,
      currentShape: {
        cachedPrefixTokens: numberAttr(
          this,
          "current-cached-prefix-tokens",
          DEFAULT_SCENARIO.currentShape.cachedPrefixTokens
        ),
        newInputTokensPerTurn: numberAttr(
          this,
          "current-new-input-tokens",
          DEFAULT_SCENARIO.currentShape.newInputTokensPerTurn
        ),
        billedOutputTokensPerTurn: numberAttr(
          this,
          "current-output-tokens",
          DEFAULT_SCENARIO.currentShape.billedOutputTokensPerTurn
        ),
        serializedAssistantTokensPerTurn: numberAttr(
          this,
          "current-assistant-tokens",
          DEFAULT_SCENARIO.currentShape.serializedAssistantTokensPerTurn
        )
      },
      candidateShape: {
        cachedPrefixTokens: numberAttr(
          this,
          "candidate-cached-prefix-tokens",
          DEFAULT_SCENARIO.candidateShape.cachedPrefixTokens
        ),
        newInputTokensPerTurn: numberAttr(
          this,
          "candidate-new-input-tokens",
          DEFAULT_SCENARIO.candidateShape.newInputTokensPerTurn
        ),
        billedOutputTokensPerTurn: numberAttr(
          this,
          "candidate-output-tokens",
          DEFAULT_SCENARIO.candidateShape.billedOutputTokensPerTurn
        ),
        serializedAssistantTokensPerTurn: numberAttr(
          this,
          "candidate-assistant-tokens",
          DEFAULT_SCENARIO.candidateShape.serializedAssistantTokensPerTurn
        )
      },
      turns: numberAttr(this, "turns", DEFAULT_SCENARIO.turns),
      tokenAxisMax: numberAttr(this, "token-axis-max", DEFAULT_SCENARIO.tokenAxisMax),
      chartBasis: chartBasisAttr(this, "chart-basis", DEFAULT_SCENARIO.chartBasis),
      currentHitRate: numberAttr(this, "current-hit-rate", DEFAULT_SCENARIO.currentHitRate),
      candidateHitRate: numberAttr(this, "candidate-hit-rate", DEFAULT_SCENARIO.candidateHitRate)
    };
  }
}

if (!customElements.get("dari-cache-cost-curve")) {
  customElements.define("dari-cache-cost-curve", DariCacheCostCurveElement);
}

function numberAttr(element: HTMLElement, name: string, fallback: number): number {
  const value = Number(element.getAttribute(name));
  return Number.isFinite(value) ? value : fallback;
}

function chartBasisAttr(element: HTMLElement, name: string, fallback: ScenarioInput["chartBasis"]): ScenarioInput["chartBasis"] {
  const value = element.getAttribute(name);
  return value === "tokens" || value === "turns" ? value : fallback;
}

function widgetStyles(): string {
  return `
    :host {
      display: block;
      color: #f0eeeb;
      font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
    }
    .widget {
      border: 1px solid #2a2620;
      background: #11100e;
      padding: 18px;
      container-type: inline-size;
    }
    header {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: start;
      margin-bottom: 16px;
    }
    h2 {
      margin: 0;
      font-size: 15px;
      line-height: 1.35;
      text-wrap: balance;
    }
    p {
      margin: 0 0 4px;
      color: #a9a29a;
      font-size: 11px;
      letter-spacing: 0.06em;
      text-transform: uppercase;
    }
    header > span {
      border: 1px solid #423b33;
      padding: 5px 8px;
      color: #f6b342;
      font-size: 12px;
      white-space: nowrap;
    }
    .summary-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 8px;
    }
    .metric-panel {
      background: #171512;
      padding: 11px 12px;
      min-width: 0;
    }
    .metric-panel span {
      display: block;
      color: #7d756d;
      font-size: 10px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }
    .metric-panel p {
      margin: 0;
      color: #a9a29a;
      font-size: 11px;
    }
    .metric-panel strong {
      display: block;
      margin: 5px 0 7px;
      font-size: 16px;
      font-variant-numeric: tabular-nums;
    }
    .curve-figure {
      position: relative;
      margin: 16px 0 0;
    }
    .zoom-rect[hidden],
    .legend-tip[hidden],
    .chart-tooltip[hidden] {
      display: none;
    }
    .legend-tip {
      position: absolute;
      z-index: 25;
      pointer-events: none;
      max-width: 260px;
      padding: 8px 10px;
      background: #171512;
      border: 1px solid #423b33;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
      font-size: 11px;
      line-height: 1.45;
      color: #a9a29a;
    }
    .legend-tip strong {
      display: block;
      margin-bottom: 3px;
      color: #f0eeeb;
      font-size: 12px;
    }
    .zoom-rect {
      position: absolute;
      z-index: 15;
      pointer-events: none;
      background: rgba(169, 162, 154, 0.1);
      border: 1px solid #a9a29a;
    }
    .chart-tooltip {
      position: absolute;
      z-index: 20;
      pointer-events: none;
      display: flex;
      flex-direction: column;
      gap: 2px;
      padding: 6px 9px;
      background: #171512;
      border: 1px solid #423b33;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
      font-size: 11px;
      color: #a9a29a;
      white-space: nowrap;
    }
    .chart-tooltip-row {
      display: flex;
      align-items: center;
      gap: 6px;
      color: #f0eeeb;
    }
    .chart-tooltip-dot {
      display: inline-block;
      width: 8px;
      height: 8px;
      flex: none;
    }
    .chart-tooltip-meta {
      color: #7d756d;
    }
    .chart-tooltip strong {
      color: #f0eeeb;
      font-size: 12px;
      font-variant-numeric: tabular-nums;
    }
    .u-legend {
      margin-top: 10px;
      font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      color: #a9a29a;
      text-align: left;
    }
    .u-legend .u-series {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      cursor: pointer;
    }
    .u-legend .u-series th,
    .u-legend .u-series td {
      font-weight: 400;
      padding: 0;
    }
    .u-legend .u-marker {
      width: 12px !important;
      height: 12px !important;
    }
    .u-legend .u-value {
      display: inline-block;
      min-width: 56px;
      color: #f0eeeb;
      margin-left: 4px;
    }
    .u-legend .u-series:first-child .u-value {
      min-width: 4ch;
      text-align: left;
    }
    .curve-figure[data-basis="tokens"] .u-legend .u-series:first-child .u-value {
      min-width: 6ch;
    }
    .u-legend .u-off {
      opacity: 0.4;
    }
    .u-cursor-pt.u-off {
      display: none;
    }
    @container (max-width: 640px) {
      .summary-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
  `;
}

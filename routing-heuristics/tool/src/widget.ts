import { renderCurveChart, renderSummary } from "./chart";
import { calculateScenario, DEFAULT_SCENARIO } from "./core/calculator";
import type { ScenarioInput } from "./core/types";

class DariCacheCostCurveElement extends HTMLElement {
  static observedAttributes = [
    "current-model",
    "candidate-model",
    "stable-prefix-tokens",
    "new-input-tokens",
    "output-tokens",
    "assistant-tokens",
    "turns",
    "current-hit-rate",
    "candidate-hit-rate",
    "config-url"
  ];

  private shadow: ShadowRoot;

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

  private async render(): Promise<void> {
    const scenario = await this.scenario();
    const result = calculateScenario(scenario);
    this.shadow.innerHTML = `
      <style>${widgetStyles()}</style>
      <article class="widget">
        <header>
          <div>
            <p>Cache Cost Curve</p>
            <h2>${result.currentModel.label} vs ${result.candidateModel.label}</h2>
          </div>
          <span>${scenario.turns} Turns</span>
        </header>
        ${renderSummary(result)}
        ${renderCurveChart(result)}
      </article>
    `;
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
      stablePrefixTokens: numberAttr(this, "stable-prefix-tokens", DEFAULT_SCENARIO.stablePrefixTokens),
      newInputTokensPerTurn: numberAttr(this, "new-input-tokens", DEFAULT_SCENARIO.newInputTokensPerTurn),
      outputTokensPerTurn: numberAttr(this, "output-tokens", DEFAULT_SCENARIO.outputTokensPerTurn),
      assistantTokensPerTurn: numberAttr(this, "assistant-tokens", DEFAULT_SCENARIO.assistantTokensPerTurn),
      turns: numberAttr(this, "turns", DEFAULT_SCENARIO.turns),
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

function widgetStyles(): string {
  return `
    :host {
      display: block;
      color: #f0eeeb;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    }
    .widget {
      border: 1px solid #302c27;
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
      font-size: 17px;
      line-height: 1.35;
      text-wrap: balance;
    }
    p {
      margin: 0 0 4px;
      color: #a9a29a;
      font-size: 12px;
      text-wrap: pretty;
    }
    header > span {
      border: 1px solid #3a342c;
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
      border: 1px solid #302c27;
      padding: 10px;
      min-width: 0;
    }
    .metric-panel span,
    .metric-panel p {
      color: #a9a29a;
      font-size: 11px;
    }
    .metric-panel strong {
      display: block;
      margin: 5px 0;
      font-size: 16px;
      font-variant-numeric: tabular-nums;
    }
    .curve-figure {
      margin: 16px 0 0;
    }
    svg {
      display: block;
      width: 100%;
      height: auto;
      min-height: 260px;
    }
    .chart-grid line {
      stroke: #28241f;
      stroke-width: 1;
    }
    .chart-grid text,
    .axis-label {
      fill: #a9a29a;
      font-size: 12px;
    }
    .axis-label-y {
      transform: rotate(-90deg);
      transform-origin: 14px center;
    }
    .axis {
      stroke: #494139;
    }
    .series {
      fill: none;
      stroke-width: 3;
      vector-effect: non-scaling-stroke;
    }
    .series-current {
      stroke: #f6b342;
      text-decoration-color: #f6b342;
    }
    .series-current span {
      background: #f6b342;
    }
    .series-cold {
      stroke: #ef6f6c;
      text-decoration-color: #ef6f6c;
    }
    .series-cold span {
      background: #ef6f6c;
    }
    .series-warm {
      stroke: #67c587;
      text-decoration-color: #67c587;
    }
    .series-warm span {
      background: #67c587;
    }
    .series-partial {
      stroke: #6fb7d9;
      text-decoration-color: #6fb7d9;
    }
    .series-partial span {
      background: #6fb7d9;
    }
    .series-baseline {
      stroke: #8b8580;
      text-decoration-color: #8b8580;
    }
    .series-baseline span {
      background: #8b8580;
    }
    .break-even line {
      stroke: #f0eeeb;
      stroke-dasharray: 4 4;
    }
    .break-even circle {
      fill: #11100e;
      stroke: #f0eeeb;
      stroke-width: 2;
    }
    .break-even text {
      fill: #f0eeeb;
      font-size: 12px;
    }
    figcaption {
      display: flex;
      flex-wrap: wrap;
      gap: 10px 16px;
      margin-top: 10px;
      color: #f0eeeb;
      font-size: 12px;
    }
    .legend-item {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      color: #f0eeeb;
      text-decoration-line: underline;
      text-decoration-thickness: 2px;
      text-underline-offset: 4px;
    }
    .legend-item span {
      display: inline-block;
      width: 16px;
      height: 3px;
    }
    @container (max-width: 640px) {
      .summary-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
  `;
}

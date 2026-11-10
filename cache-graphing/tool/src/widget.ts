import uPlotCss from "uplot/dist/uPlot.min.css?inline";

import { createCurveChart, renderSummary, type CurveChart } from "./chart";
import { calculateScenario, DEFAULT_SCENARIO } from "./core/calculator";
import { isThinkingLevel, modelById, pricingForModel } from "./core/pricing";
import type {
  ModelPricing,
  ScenarioInput,
  ScenarioPricingOverrides,
  ThinkingLevel,
  TokenShape
} from "./core/types";

type WidgetConfig = {
  scenario: ScenarioInput;
  pricingOverrides: ScenarioPricingOverrides;
};

type LegacyShapeConfig = Partial<TokenShape> & { cachedPrefixTokens?: number };

type RemoteWidgetConfig = Partial<Omit<ScenarioInput, "currentShape" | "candidateShape">> & {
  currentShape?: LegacyShapeConfig;
  candidateShape?: LegacyShapeConfig;
  currentPricing?: Partial<ModelPricing>;
  candidatePricing?: Partial<ModelPricing>;
  currentThinkingLevel?: ThinkingLevel;
  candidateThinkingLevel?: ThinkingLevel;
  currentFastMode?: boolean;
  candidateFastMode?: boolean;
};

class DariCacheCostCurveElement extends HTMLElement {
  static observedAttributes = [
    "current-model",
    "candidate-model",
    "current-thinking-level",
    "candidate-thinking-level",
    "current-fast-mode",
    "candidate-fast-mode",
    "branch-prefix-tokens",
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
    "anthropic-write-mode",
    "current-input-rate",
    "current-cached-input-rate",
    "current-output-rate",
    "current-cache-write-rate",
    "current-cache-write-5m-rate",
    "current-cache-write-1h-rate",
    "candidate-input-rate",
    "candidate-cached-input-rate",
    "candidate-output-rate",
    "candidate-cache-write-rate",
    "candidate-cache-write-5m-rate",
    "candidate-cache-write-1h-rate",
    "config-url"
  ];

  private shadow: ShadowRoot;
  private chart: CurveChart | null = null;
  private renderVersion = 0;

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
    this.renderVersion += 1;
    this.chart?.destroy();
    this.chart = null;
  }

  private async render(): Promise<void> {
    const version = (this.renderVersion += 1);
    try {
      const config = await this.config();
      if (this.isStaleRender(version)) return;

      const result = calculateScenario(config.scenario, config.pricingOverrides);
      if (this.isStaleRender(version)) return;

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
            <span>${
              config.scenario.chartBasis === "turns"
                ? `${config.scenario.turns} Turns`
                : `${config.scenario.tokenAxisMax} Tokens`
            }</span>
          </header>
          ${renderSummary(result)}
          <figure class="curve-figure" id="widget-chart" data-basis="${config.scenario.chartBasis}"></figure>
        </article>
      `;
      const container = this.shadow.getElementById("widget-chart");
      if (container) this.chart = createCurveChart(container, result);
    } catch (error) {
      if (this.isStaleRender(version)) return;
      this.renderError(error);
    }
  }

  private isStaleRender(version: number): boolean {
    return version !== this.renderVersion || !this.isConnected;
  }

  private renderError(error: unknown): void {
    const message = error instanceof Error ? error.message : String(error);
    this.chart?.destroy();
    this.chart = null;
    this.shadow.innerHTML = `
      <style>${uPlotCss}${widgetStyles()}</style>
      <article class="widget widget-error">
        <header>
          <div>
            <p>Cache Cost Curve</p>
            <h2>Unable To Render Curve</h2>
          </div>
        </header>
        <p class="error-message">${escapeHtml(message)}</p>
      </article>
    `;
  }

  private async config(): Promise<WidgetConfig> {
    const remote = await this.remoteConfig();
    const currentModelId =
      this.getAttribute("current-model") ?? remote.currentModelId ?? DEFAULT_SCENARIO.currentModelId;
    const candidateModelId =
      this.getAttribute("candidate-model") ?? remote.candidateModelId ?? DEFAULT_SCENARIO.candidateModelId;
    const currentThinkingLevel = thinkingLevelFromConfig(
      this,
      "current",
      remote.currentThinkingLevel,
      currentModelId
    );
    const candidateThinkingLevel = thinkingLevelFromConfig(
      this,
      "candidate",
      remote.candidateThinkingLevel,
      candidateModelId
    );
    const currentFastMode = booleanAttr(
      this,
      "current-fast-mode",
      booleanValue(remote.currentFastMode, false)
    );
    const candidateFastMode = booleanAttr(
      this,
      "candidate-fast-mode",
      booleanValue(remote.candidateFastMode, false)
    );
    const currentShapeFallback = shapeFallbackForModel(
      DEFAULT_SCENARIO.currentShape,
      currentModelId,
      currentThinkingLevel
    );
    const candidateShapeFallback = shapeFallbackForModel(
      DEFAULT_SCENARIO.candidateShape,
      candidateModelId,
      candidateThinkingLevel
    );
    const scenario: ScenarioInput = {
      ...DEFAULT_SCENARIO,
      currentModelId,
      candidateModelId,
      branchPrefixTokens: branchPrefixFromConfig(this, remote),
      currentShape: shapeFromConfig(this, "current", remote.currentShape, currentShapeFallback),
      candidateShape: shapeFromConfig(this, "candidate", remote.candidateShape, candidateShapeFallback),
      turns: numberAttr(this, "turns", numberValue(remote.turns, DEFAULT_SCENARIO.turns)),
      tokenAxisMax: numberAttr(this, "token-axis-max", numberValue(remote.tokenAxisMax, DEFAULT_SCENARIO.tokenAxisMax)),
      chartBasis: chartBasisAttr(this, "chart-basis", chartBasisValue(remote.chartBasis, DEFAULT_SCENARIO.chartBasis)),
      currentHitRate: numberAttr(
        this,
        "current-hit-rate",
        numberValue(remote.currentHitRate, DEFAULT_SCENARIO.currentHitRate)
      ),
      candidateHitRate: numberAttr(
        this,
        "candidate-hit-rate",
        numberValue(remote.candidateHitRate, DEFAULT_SCENARIO.candidateHitRate)
      ),
      anthropicWriteMode: writeModeAttr(
        this,
        "anthropic-write-mode",
        writeModeValue(remote.anthropicWriteMode, DEFAULT_SCENARIO.anthropicWriteMode)
      )
    };
    const currentPricing: ModelPricing = {
      ...pricingForModel(currentModelId, currentFastMode),
      ...(remote.currentPricing ?? {}),
      ...pricingAttrs(this, "current")
    };
    const candidatePricing: ModelPricing = {
      ...pricingForModel(candidateModelId, candidateFastMode),
      ...(remote.candidatePricing ?? {}),
      ...pricingAttrs(this, "candidate")
    };
    return { scenario, pricingOverrides: { currentPricing, candidatePricing } };
  }

  private async remoteConfig(): Promise<RemoteWidgetConfig> {
    const configUrl = this.getAttribute("config-url");
    if (!configUrl) return {};

    const response = await fetch(configUrl);
    if (!response.ok) throw new Error(`Config fetch failed: ${response.status} ${response.statusText}`);
    return (await response.json()) as RemoteWidgetConfig;
  }
}

if (!customElements.get("dari-cache-cost-curve")) {
  customElements.define("dari-cache-cost-curve", DariCacheCostCurveElement);
}

function shapeFromConfig(
  element: HTMLElement,
  side: "current" | "candidate",
  remoteShape: LegacyShapeConfig | undefined,
  fallback: TokenShape
): TokenShape {
  return {
    newInputTokensPerTurn: numberAttr(
      element,
      `${side}-new-input-tokens`,
      numberValue(remoteShape?.newInputTokensPerTurn, fallback.newInputTokensPerTurn)
    ),
    billedOutputTokensPerTurn: numberAttr(
      element,
      `${side}-output-tokens`,
      numberValue(remoteShape?.billedOutputTokensPerTurn, fallback.billedOutputTokensPerTurn)
    ),
    serializedAssistantTokensPerTurn: numberAttr(
      element,
      `${side}-assistant-tokens`,
      numberValue(remoteShape?.serializedAssistantTokensPerTurn, fallback.serializedAssistantTokensPerTurn)
    )
  };
}

function shapeFallbackForModel(
  fallback: TokenShape,
  modelId: string,
  thinkingLevel: ThinkingLevel
): TokenShape {
  const model = modelById(modelId);
  return {
    ...fallback,
    billedOutputTokensPerTurn: model.averageOutputTokens[thinkingLevel] ?? fallback.billedOutputTokensPerTurn
  };
}

function thinkingLevelFromConfig(
  element: HTMLElement,
  side: "current" | "candidate",
  remoteValue: ThinkingLevel | undefined,
  modelId: string
): ThinkingLevel {
  const value = element.getAttribute(`${side}-thinking-level`) ?? remoteValue;
  const model = modelById(modelId);
  return typeof value === "string" && isThinkingLevel(value) && model.supportedThinkingLevels.includes(value)
    ? value
    : model.defaultThinkingLevel;
}

function branchPrefixFromConfig(element: HTMLElement, remote: RemoteWidgetConfig): number {
  const remoteLegacyCurrent = numberValue(remote.currentShape?.cachedPrefixTokens, Number.NaN);
  const remoteLegacyCandidate = numberValue(remote.candidateShape?.cachedPrefixTokens, Number.NaN);
  const remoteFallback = numberValue(
    remote.branchPrefixTokens,
    Number.isFinite(remoteLegacyCurrent)
      ? remoteLegacyCurrent
      : Number.isFinite(remoteLegacyCandidate)
        ? remoteLegacyCandidate
        : DEFAULT_SCENARIO.branchPrefixTokens
  );
  const legacyCandidate = numberAttr(element, "candidate-cached-prefix-tokens", remoteFallback);
  const legacyCurrent = numberAttr(element, "current-cached-prefix-tokens", legacyCandidate);
  return numberAttr(element, "branch-prefix-tokens", legacyCurrent);
}

function pricingAttrs(element: HTMLElement, side: "current" | "candidate"): Partial<ModelPricing> {
  const pricing: Partial<ModelPricing> = {};
  setPricingAttr(pricing, "input", optionalNumberAttr(element, `${side}-input-rate`));
  setPricingAttr(pricing, "cachedInput", optionalNumberAttr(element, `${side}-cached-input-rate`));
  setPricingAttr(pricing, "output", optionalNumberAttr(element, `${side}-output-rate`));
  setPricingAttr(pricing, "cacheWrite", optionalNumberAttr(element, `${side}-cache-write-rate`));
  setPricingAttr(pricing, "cacheWrite5m", optionalNumberAttr(element, `${side}-cache-write-5m-rate`));
  setPricingAttr(pricing, "cacheWrite1h", optionalNumberAttr(element, `${side}-cache-write-1h-rate`));
  return pricing;
}

function setPricingAttr<K extends keyof ModelPricing>(pricing: Partial<ModelPricing>, key: K, value: number | undefined): void {
  if (value !== undefined) pricing[key] = value;
}

function numberAttr(element: HTMLElement, name: string, fallback: number): number {
  return optionalNumberAttr(element, name) ?? fallback;
}

function booleanAttr(element: HTMLElement, name: string, fallback: boolean): boolean {
  const rawValue = element.getAttribute(name);
  if (rawValue === null) return fallback;
  if (rawValue === "") return true;
  return booleanValue(rawValue, fallback);
}

function booleanValue(value: unknown, fallback: boolean): boolean {
  if (value === true || value === "true" || value === "1") return true;
  if (value === false || value === "false" || value === "0") return false;
  return fallback;
}

function optionalNumberAttr(element: HTMLElement, name: string): number | undefined {
  const rawValue = element.getAttribute(name);
  if (rawValue === null || rawValue.trim() === "") return undefined;
  const value = Number(rawValue);
  return Number.isFinite(value) ? value : undefined;
}

function numberValue(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function chartBasisAttr(element: HTMLElement, name: string, fallback: ScenarioInput["chartBasis"]): ScenarioInput["chartBasis"] {
  const value = element.getAttribute(name);
  return chartBasisValue(value, fallback);
}

function chartBasisValue(value: unknown, fallback: ScenarioInput["chartBasis"]): ScenarioInput["chartBasis"] {
  return value === "tokens" || value === "turns" ? value : fallback;
}

function writeModeAttr(
  element: HTMLElement,
  name: string,
  fallback: ScenarioInput["anthropicWriteMode"]
): ScenarioInput["anthropicWriteMode"] {
  return writeModeValue(element.getAttribute(name), fallback);
}

function writeModeValue(value: unknown, fallback: ScenarioInput["anthropicWriteMode"]): ScenarioInput["anthropicWriteMode"] {
  return value === "1h" || value === "5m" ? value : fallback;
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => {
    switch (char) {
      case "&":
        return "&amp;";
      case "<":
        return "&lt;";
      case ">":
        return "&gt;";
      case '"':
        return "&quot;";
      default:
        return "&#039;";
    }
  });
}

function widgetStyles(): string {
  return `
    /* Hosts can restyle the frame through the --dcc-* custom properties. */
    :host {
      display: block;
      color: var(--dcc-ink, #f0eeeb);
      font-family: var(--dcc-font, "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace);
    }
    .widget {
      border: 1px solid var(--dcc-rule, #2a2620);
      background: var(--dcc-bg, #11100e);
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
      color: var(--dcc-muted, #a9a29a);
      font-size: 11px;
      letter-spacing: 0.06em;
      text-transform: uppercase;
    }
    .error-message {
      margin: 0;
      color: var(--dcc-ink, #f0eeeb);
      font-size: 12px;
      letter-spacing: 0;
      line-height: 1.5;
      text-transform: none;
    }
    header > span {
      border: 1px solid var(--dcc-rule-strong, #423b33);
      padding: 5px 8px;
      color: var(--dcc-accent, #f6b342);
      font-size: 12px;
      white-space: nowrap;
    }
    .summary-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 8px;
    }
    .metric-panel {
      background: var(--dcc-panel, #171512);
      padding: 11px 12px;
      min-width: 0;
    }
    .metric-panel span {
      display: block;
      color: var(--dcc-faint, #7d756d);
      font-size: 10px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }
    .metric-panel p {
      margin: 0;
      color: var(--dcc-muted, #a9a29a);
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
      background: var(--dcc-panel, #171512);
      border: 1px solid var(--dcc-rule-strong, #423b33);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
      font-size: 11px;
      line-height: 1.45;
      color: var(--dcc-muted, #a9a29a);
    }
    .legend-tip strong {
      display: block;
      margin-bottom: 3px;
      color: var(--dcc-ink, #f0eeeb);
      font-size: 12px;
    }
    .zoom-rect {
      position: absolute;
      z-index: 15;
      pointer-events: none;
      background: rgba(169, 162, 154, 0.1);
      border: 1px solid var(--dcc-muted, #a9a29a);
    }
    .chart-tooltip {
      position: absolute;
      z-index: 20;
      pointer-events: none;
      display: flex;
      flex-direction: column;
      gap: 2px;
      padding: 6px 9px;
      background: var(--dcc-panel, #171512);
      border: 1px solid var(--dcc-rule-strong, #423b33);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
      font-size: 11px;
      color: var(--dcc-muted, #a9a29a);
      white-space: nowrap;
    }
    .chart-tooltip-row {
      display: flex;
      align-items: center;
      gap: 6px;
      color: var(--dcc-ink, #f0eeeb);
    }
    .chart-tooltip-dot {
      display: inline-block;
      width: 8px;
      height: 8px;
      flex: none;
    }
    .chart-tooltip-meta {
      color: var(--dcc-faint, #7d756d);
    }
    .chart-tooltip strong {
      color: var(--dcc-ink, #f0eeeb);
      font-size: 12px;
      font-variant-numeric: tabular-nums;
    }
    .u-legend {
      margin-top: 10px;
      font-family: var(--dcc-font, "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace);
      font-size: 12px;
      color: var(--dcc-muted, #a9a29a);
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
      color: var(--dcc-ink, #f0eeeb);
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

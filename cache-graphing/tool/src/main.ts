import "./styles.css";
import "uplot/dist/uPlot.min.css";

import { createCurveChart, renderSummary, scenarioLabels, type CurveChart } from "./chart";
import { calculateScenario, DEFAULT_SCENARIO, formatTokens, formatUsd } from "./core/calculator";
import {
  defaultCacheHitProbabilityForModel,
  defaultModelIdForProvider,
  isThinkingLevel,
  modelById,
  modelsForProvider,
  pricingForModel,
  shortModelLabel,
  thinkingLevelLabel
} from "./core/pricing";
import type {
  ChartBasis,
  CostBucket,
  CurveResult,
  ModelPreset,
  Provider,
  ScenarioInput,
  ThinkingLevel,
  TokenShape
} from "./core/types";

type ControlTab = "models" | "shape" | "assumptions";

const CONTROL_TABS: Array<{ id: ControlTab; label: string }> = [
  { id: "models", label: "Models" },
  { id: "shape", label: "Shape" },
  { id: "assumptions", label: "Assumptions" }
];

const PROVIDER_OPTIONS: Array<{ id: Provider; label: string }> = [
  { id: "openai", label: "OpenAI" },
  { id: "anthropic", label: "Anthropic" },
  { id: "fireworks", label: "Fireworks" },
  { id: "meta", label: "Meta" }
];

type AppState = ScenarioInput & {
  currentPricing: ModelPreset["pricing"];
  candidatePricing: ModelPreset["pricing"];
  currentThinkingLevel: ThinkingLevel;
  candidateThinkingLevel: ThinkingLevel;
  currentFastMode: boolean;
  candidateFastMode: boolean;
  controlTab: ControlTab;
};

const root = document.querySelector<HTMLElement>("#app");
if (!root) throw new Error("Missing #app root.");
const app: HTMLElement = root;

let state: AppState = initialState();

let pendingFocusId: string | null = null;
let globalSelectListenersBound = false;
let openSelectRef: { trigger: HTMLElement; menu: HTMLElement } | null = null;
let curveChart: CurveChart | null = null;

// Esc closes an open info / first-turn-breakdown card first, taking priority over
// the chart's own R/Esc reset (capture phase + stopPropagation keeps the keypress
// from reaching the chart's document handler). With no card focused, Esc falls
// through to the chart reset.
document.addEventListener(
  "keydown",
  (event) => {
    if (event.key !== "Escape") return;
    const active = document.activeElement as HTMLElement | null;
    const card = active?.closest<HTMLElement>(".chart-info, .breakdown-trigger, .info-wrap");
    if (card) {
      event.stopPropagation();
      event.preventDefault();
      card.blur();
    }
  },
  true
);

render();

function render(): void {
  const scenario = scenarioFromState();
  const result = calculateScenario(scenario, {
    currentPricing: state.currentPricing,
    candidatePricing: state.candidatePricing
  });

  app.innerHTML = `
    <div class="app-shell">
      <header class="topbar">
        <p class="product-label">Routing Heuristics</p>
        <h1>Cache Cost Curve</h1>
      </header>

      <section class="workspace" aria-label="Cache cost calculator">
        <aside class="control-panel" aria-label="Scenario controls">
          ${renderControlTabs()}
          ${renderControlPanel(result)}
        </aside>

        <section class="visual-panel" aria-label="Cost curve results">
          ${renderVisualPanel(result)}
        </section>
      </section>
    </div>
  `;

  bindEvents();
  mountChart(result);
  restorePendingFocus();
}

function mountChart(result: CurveResult): void {
  curveChart?.destroy();
  curveChart = null;
  const container = document.getElementById("chart-slot");
  if (container) curveChart = createCurveChart(container, result);
}

function renderControlTabs(): string {
  return `
    <div class="tab-list control-tabs" role="tablist" aria-label="Scenario Control Sections">
      ${CONTROL_TABS.map((tab) => renderTabButton("control", tab.id, tab.label, state.controlTab)).join("")}
    </div>
  `;
}

function renderControlPanel(result: CurveResult): string {
  const contentByTab: Record<ControlTab, string> = {
    models: renderModelControls(),
    shape: renderTokenControls(),
    assumptions: renderAssumptionControls(result.warnings)
  };

  return `
    ${CONTROL_TABS.map(
      (tab) => `
      <div
        class="tab-panel control-tab-panel"
        id="control-panel-${tab.id}"
        role="tabpanel"
        aria-labelledby="control-tab-${tab.id}"
        ${tab.id === state.controlTab ? "" : "hidden"}
      >
        ${contentByTab[tab.id]}
      </div>`
    ).join("")}
  `;
}

function renderModelControls(): string {
  return `
    <section class="panel-section">
      <h2>Models</h2>
      <div class="model-selector-stack">
        ${renderProviderModelSelector("current", "Current Cached", state.currentModelId)}
        ${renderProviderModelSelector("candidate", "Switch Candidate", state.candidateModelId)}
      </div>
      <div class="rate-grid">
        ${renderRateInputs("current", "Current Rates", state.currentPricing, modelById(state.currentModelId).provider)}
        ${renderRateInputs("candidate", "Candidate Rates", state.candidatePricing, modelById(state.candidateModelId).provider)}
      </div>
    </section>
  `;
}

function renderProviderModelSelector(side: "current" | "candidate", title: string, modelId: string): string {
  const model = modelById(modelId);
  const thinkingLevel = side === "current" ? state.currentThinkingLevel : state.candidateThinkingLevel;
  const fastMode = side === "current" ? state.currentFastMode : state.candidateFastMode;
  const outputTokens = model.averageOutputTokens[thinkingLevel];
  const modeOptions: SelectOption[] = [{ value: "standard", label: "Standard" }];
  if (model.supportsFastMode) modeOptions.push({ value: "fast", label: "Fast Mode" });

  return `
    <fieldset class="model-selector">
      <legend>${title}</legend>
      <div class="model-select-row">
        <label>
          <span>Provider</span>
          ${customSelect(
            `${side}Provider`,
            PROVIDER_OPTIONS.map((option) => ({ value: option.id, label: option.label })),
            model.provider,
            `${title} provider`
          )}
        </label>
        <label>
          <span>Model</span>
          ${customSelect(
            `${side}ModelId`,
            modelsForProvider(model.provider).map((option) => ({ value: option.id, label: shortModelLabel(option) })),
            model.id,
            `${title} model`
          )}
        </label>
      </div>
      <div class="model-config-row">
        <label>
          <span>Thinking Level</span>
          ${customSelect(
            `${side}ThinkingLevel`,
            model.supportedThinkingLevels.map((level) => ({ value: level, label: thinkingLevelLabel(level) })),
            thinkingLevel,
            `${title} thinking level`
          )}
        </label>
        <label>
          <span>Serving Mode</span>
          ${customSelect(`${side}FastMode`, modeOptions, fastMode ? "fast" : "standard", `${title} serving mode`)}
        </label>
      </div>
      <p class="model-meta">
        <span>${formatTokens(model.contextWindow)} Context</span>
        <span>${outputTokens === undefined ? "Custom" : formatTokens(outputTokens)} Catalog Avg Output</span>
      </p>
    </fieldset>
  `;
}

function renderTokenControls(): string {
  return `
    <section class="panel-section">
      <h2 class="section-title">
        <span>Conversation Shape</span>
        ${infoMarker(
          "Conversation Shape Definitions",
          `
            <span class="info-card-row"><strong>Branch Prefix</strong><span>Prior conversation tokens sent on the next request. The current model may read these from cache; the switch candidate pays them cold on turn 1.</span></span>
            <span class="info-card-row"><strong>New Input / Turn</strong><span>Expected fresh user, tool, or context tokens added by each future request.</span></span>
            <span class="info-card-row"><strong>Billed Output / Turn</strong><span>Expected generated tokens charged by the provider, including billed reasoning tokens.</span></span>
            <span class="info-card-row"><strong>Serialized Assistant / Turn</strong><span>Assistant tokens sent back in later prompts. This can be lower than billed output when hidden reasoning is not serialized.</span></span>
          `
        )}
      </h2>
      <fieldset class="branch-prefix-settings">
        <legend>Branch Point</legend>
        <label>
          <span>Branch Prefix</span>
          ${numberField("branchPrefixTokens", state.branchPrefixTokens, { min: 0, step: 128, unit: "tok" })}
        </label>
      </fieldset>
      <div class="token-shape-grid">
        ${renderTokenShapeInputs("current", "Current Cached", state.currentShape)}
        ${renderTokenShapeInputs("candidate", "Switch Candidate", state.candidateShape)}
      </div>
      <fieldset class="horizon-settings">
        <legend>Chart Horizon</legend>
        <label>
          <span>Future Turns</span>
          ${numberField("turns", state.turns, { min: 1, max: 1000, step: 1, unit: "turns" })}
        </label>
        <label>
          <span>Token Axis Max</span>
          ${numberField("tokenAxisMax", state.tokenAxisMax, { min: 1, max: 2000000, step: 1024, unit: "tok" })}
        </label>
      </fieldset>
    </section>
  `;
}

function infoMarker(title: string, body: string): string {
  const id = `info-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "")}`;
  return `
    <span class="info-wrap">
      <button class="info-marker" type="button" aria-label="${escapeHtml(title)}" aria-describedby="${id}">i</button>
      <span class="info-card" id="${id}" role="tooltip">
        <strong>${escapeHtml(title)}</strong>
        ${body}
      </span>
    </span>
  `;
}

function renderTokenShapeInputs(side: "current" | "candidate", title: string, shape: TokenShape): string {
  return `
    <fieldset class="token-shape-card">
      <legend>${title}</legend>
      <label>
        <span>New Input / Turn</span>
        ${numberField(`${side}Shape.newInputTokensPerTurn`, shape.newInputTokensPerTurn, { min: 0, step: 100, unit: "tok" })}
      </label>
      <label>
        <span>Billed Output / Turn</span>
        ${numberField(`${side}Shape.billedOutputTokensPerTurn`, shape.billedOutputTokensPerTurn, { min: 0, step: 100, unit: "tok" })}
      </label>
      <label>
        <span>Serialized Assistant / Turn</span>
        ${numberField(`${side}Shape.serializedAssistantTokensPerTurn`, shape.serializedAssistantTokensPerTurn, { min: 0, step: 100, unit: "tok" })}
      </label>
    </fieldset>
  `;
}

function renderAssumptionControls(warnings: string[]): string {
  return `
    <section class="panel-section">
      <h2>Assumptions</h2>
      <label class="slider-label">
        <span>Current Cache Hit Probability ${hitPctField("current")}</span>
        <input id="current-hit-slider" data-field="currentHitRate" type="range" min="0" max="1" step="0.01" value="${state.currentHitRate}" style="--range-pct: ${Math.round(state.currentHitRate * 100)}%" />
      </label>
      <label class="slider-label">
        <span>Candidate Cache Hit Probability ${hitPctField("candidate")}</span>
        <input id="candidate-hit-slider" data-field="candidateHitRate" type="range" min="0" max="1" step="0.01" value="${state.candidateHitRate}" style="--range-pct: ${Math.round(state.candidateHitRate * 100)}%" />
      </label>
      <label>
        <span>Anthropic Write Tier</span>
        ${customSelect(
          "anthropicWriteMode",
          [
            { value: "5m", label: "5m Write" },
            { value: "1h", label: "1h Write" }
          ],
          state.anthropicWriteMode,
          "Anthropic write price tier"
        )}
      </label>
      <ul class="warning-list" id="warning-list">
        ${renderWarningItems(warnings)}
      </ul>
    </section>
  `;
}

function renderWarningItems(warnings: string[]): string {
  return warnings.map((warning) => `<li>${escapeHtml(warning)}</li>`).join("");
}

function renderCostBreakdown(result: CurveResult): string {
  // On the first turn the candidate cache is always cold, so "Becomes Warm" and
  // "Always Cold" are identical here — collapse them into one cold-start row.
  const labels = scenarioLabels(result);
  const rows: Array<[string, CostBucket]> = [
    [labels.stay, result.firstTurn.stay],
    [labels.switchColdStart, result.firstTurn.switchCold],
    [labels.noCache, result.firstTurn.noCache]
  ];
  return `
    <section class="breakdown">
      <div>
        <h2>${result.chartBasis === "turns" ? "First-Turn Breakdown" : "Max-Token Horizon Breakdown"}</h2>
        <p>${
          result.chartBasis === "turns"
            ? "Token counts are probability-weighted expected values, with cached tokens treated as a subset of input tokens."
            : "Rows sum the fixed future-turn horizon at the token-axis maximum."
        }</p>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Scenario</th>
              <th>Cached</th>
              <th>Uncached</th>
              <th>Write</th>
              <th>Output</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map(
                ([label, bucket]) => `
                <tr>
                  <td>${label}</td>
                  <td>${formatTokens(bucket.cachedInputTokens)}</td>
                  <td>${formatTokens(bucket.uncachedInputTokens)}</td>
                  <td>${formatTokens(bucket.cacheWriteTokens)}</td>
                  <td>${formatTokens(bucket.outputTokens)}</td>
                  <td>${formatUsd(bucket.totalCost)}</td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </section>
  `;
}

function renderVisualPanel(result: CurveResult): string {
  return `
    <div class="visual-header">
      <div>
        <h2>${result.currentModel.label} vs ${result.candidateModel.label}</h2>
        <p id="visual-subtitle">${subtitleText()}</p>
      </div>
      <div class="visual-actions">
        ${renderChartBasisToggle()}
        <button class="secondary-button" type="button" data-action="copy-embed">Copy Embed</button>
      </div>
    </div>
    <figure class="curve-figure" id="chart-slot" data-basis="${state.chartBasis}" aria-label="Cumulative cost curve">
      <div class="chart-info" tabindex="0" role="note" aria-label="Chart controls">
        i
        <div class="chart-info-pop">
          <strong>Chart Controls</strong>
          Scroll or pinch to zoom toward the cursor · drag a box to zoom to it · right-click and drag to pan · double-click, R, or Esc to reset · click a legend label to hide a line · click a point to pin its value · hover a legend label for what it means
        </div>
      </div>
    </figure>
    ${renderResultDetails(result)}
  `;
}

function subtitleText(): string {
  if (state.chartBasis === "tokens") {
    return `Projected ${state.turns}-turn cost across 0 to ${formatTokens(state.tokenAxisMax)} starting reusable tokens.`;
  }
  return `Projected cumulative cost across ${state.turns} future turns.`;
}

function renderChartBasisToggle(): string {
  const options: Array<{ value: ChartBasis; label: string }> = [
    { value: "turns", label: "Turns" },
    { value: "tokens", label: "Tokens" }
  ];
  return `
    <div class="basis-toggle" role="group" aria-label="Chart Basis">
      ${options
        .map(
          (option) => `
          <button
            type="button"
            data-chart-basis="${option.value}"
            aria-pressed="${state.chartBasis === option.value}"
          >${option.label}</button>`
        )
        .join("")}
    </div>
  `;
}

function renderResultDetails(result: CurveResult): string {
  return `
    <section class="result-details" id="result-details" aria-label="Cost curve details">
      ${renderResultDetailsInner(result)}
    </section>
  `;
}

function renderResultDetailsInner(result: CurveResult): string {
  return `
    <div class="detail-bar">
      <span class="detail-label">Summary</span>
      <div class="breakdown-trigger" tabindex="0" role="button" aria-label="Show first-turn breakdown">
        <span class="breakdown-trigger-text">First Turn Breakdown</span>
        <div class="breakdown-card" role="tooltip">${renderCostBreakdown(result)}</div>
      </div>
    </div>
    <div class="detail-summary">${renderSummary(result)}</div>
  `;
}

let visualUpdatePending = false;

function scheduleVisualUpdate(): void {
  if (visualUpdatePending) return;
  visualUpdatePending = true;
  requestAnimationFrame(() => {
    visualUpdatePending = false;
    updateVisual();
  });
}

function updateVisual(): void {
  const result = calculateScenario(scenarioFromState(), {
    currentPricing: state.currentPricing,
    candidatePricing: state.candidatePricing
  });
  curveChart?.update(result);
  const details = document.getElementById("result-details");
  if (details) details.innerHTML = renderResultDetailsInner(result);
  const subtitle = document.getElementById("visual-subtitle");
  if (subtitle) subtitle.textContent = subtitleText();
  const warningList = document.getElementById("warning-list");
  if (warningList) warningList.innerHTML = renderWarningItems(result.warnings);
}

function renderTabButton<T extends string>(scope: "control", id: T, label: string, active: T): string {
  const selected = id === active;
  return `
    <button
      id="${scope}-tab-${id}"
      class="tab-button"
      type="button"
      role="tab"
      aria-selected="${selected}"
      aria-controls="${scope}-panel-${id}"
      tabindex="${selected ? "0" : "-1"}"
      data-${scope}-tab="${id}"
    >
      ${label}
    </button>
  `;
}

function bindEvents(): void {
  bindTabEvents();
  bindCustomSelects();

  app.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>("[data-field]").forEach((input) => {
    input.addEventListener("input", () => updateField(input));
    input.addEventListener("change", () => updateField(input));
  });

  app.querySelector<HTMLButtonElement>('[data-action="reset"]')?.addEventListener("click", () => {
    state = initialState();
    render();
  });
  app.querySelector<HTMLButtonElement>('[data-action="copy-embed"]')?.addEventListener("click", copyEmbed);
  app.querySelectorAll<HTMLButtonElement>("[data-chart-basis]").forEach((button) => {
    button.addEventListener("click", () => {
      const nextBasis = button.dataset.chartBasis;
      if (!isChartBasis(nextBasis) || state.chartBasis === nextBasis) return;
      state.chartBasis = nextBasis;
      render();
    });
  });
}

function bindTabEvents(): void {
  app.querySelectorAll<HTMLButtonElement>("[data-control-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      if (isControlTab(button.dataset.controlTab)) activateControlTab(button.dataset.controlTab);
    });
  });

  app.querySelectorAll<HTMLElement>("[role='tablist']").forEach((tabList) => {
    tabList.addEventListener("keydown", handleTabKeydown);
  });
}

function handleTabKeydown(event: KeyboardEvent): void {
  if (!(event.target instanceof HTMLButtonElement)) return;
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;

  const tabList = event.currentTarget;
  if (!(tabList instanceof HTMLElement)) return;

  const tabs = Array.from(tabList.querySelectorAll<HTMLButtonElement>("[role='tab']"));
  const currentIndex = tabs.indexOf(event.target);
  if (currentIndex === -1) return;

  event.preventDefault();
  let nextIndex = currentIndex;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = tabs.length - 1;
  if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
  if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % tabs.length;

  const nextTab = tabs[nextIndex];
  if (isControlTab(nextTab.dataset.controlTab)) activateControlTab(nextTab.dataset.controlTab, true);
}

function activateControlTab(tab: ControlTab, restoreFocus = false): void {
  state.controlTab = tab;
  pendingFocusId = restoreFocus ? `control-tab-${tab}` : null;
  render();
}

function restorePendingFocus(): void {
  if (!pendingFocusId) return;
  const element = document.getElementById(pendingFocusId);
  pendingFocusId = null;
  element?.focus();
}

function updateField(input: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement): void {
  const field = input.dataset.field;
  if (!field) return;

  if (field === "currentHitRate" || field === "candidateHitRate") {
    const side = field === "currentHitRate" ? "current" : "candidate";
    state[field] = Number(input.value);
    input.style.setProperty("--range-pct", `${Math.round(state[field] * 100)}%`);
    syncHitNumber(side);
    scheduleVisualUpdate();
    return;
  }
  if (field === "currentHitPct" || field === "candidateHitPct") {
    const side = field === "currentHitPct" ? "current" : "candidate";
    const rateField = side === "current" ? "currentHitRate" : "candidateHitRate";
    state[rateField] = clampPct(Number(input.value)) / 100;
    syncHitSlider(side);
    scheduleVisualUpdate();
    return;
  }
  if (isNumericScenarioField(field)) {
    state[field] = Number(input.value);
    scheduleVisualUpdate();
    return;
  }
  if (updateTokenShapeField(field, Number(input.value))) {
    scheduleVisualUpdate();
    return;
  }
  updateRateField(field, Number(input.value));
  scheduleVisualUpdate();
}

function setSelectedModel(side: "current" | "candidate", modelId: string): void {
  const selected = modelById(modelId);
  const thinkingLevel = selected.defaultThinkingLevel;
  const outputTokens = selected.averageOutputTokens[thinkingLevel];
  if (side === "current") {
    state.currentModelId = selected.id;
    state.currentThinkingLevel = thinkingLevel;
    state.currentFastMode = false;
    state.currentPricing = pricingForModel(selected.id);
    state.currentHitRate = defaultCacheHitProbabilityForModel(selected.id);
    if (outputTokens !== undefined) state.currentShape.billedOutputTokensPerTurn = outputTokens;
  } else {
    state.candidateModelId = selected.id;
    state.candidateThinkingLevel = thinkingLevel;
    state.candidateFastMode = false;
    state.candidatePricing = pricingForModel(selected.id);
    state.candidateHitRate = defaultCacheHitProbabilityForModel(selected.id);
    if (outputTokens !== undefined) state.candidateShape.billedOutputTokensPerTurn = outputTokens;
  }
}

function setThinkingLevel(side: "current" | "candidate", value: string): boolean {
  const modelId = side === "current" ? state.currentModelId : state.candidateModelId;
  const model = modelById(modelId);
  if (!isThinkingLevel(value) || !model.supportedThinkingLevels.includes(value)) return false;

  const outputTokens = model.averageOutputTokens[value];
  if (side === "current") {
    state.currentThinkingLevel = value;
    if (outputTokens !== undefined) state.currentShape.billedOutputTokensPerTurn = outputTokens;
  } else {
    state.candidateThinkingLevel = value;
    if (outputTokens !== undefined) state.candidateShape.billedOutputTokensPerTurn = outputTokens;
  }
  return true;
}

function setFastMode(side: "current" | "candidate", value: string): boolean {
  if (value !== "standard" && value !== "fast") return false;
  const modelId = side === "current" ? state.currentModelId : state.candidateModelId;
  const enabled = value === "fast";
  if (enabled && !modelById(modelId).supportsFastMode) return false;

  if (side === "current") {
    state.currentFastMode = enabled;
    state.currentPricing = pricingForModel(modelId, enabled);
  } else {
    state.candidateFastMode = enabled;
    state.candidatePricing = pricingForModel(modelId, enabled);
  }
  return true;
}

function commitSelect(field: string, value: string): void {
  if (field === "currentProvider" || field === "candidateProvider") {
    if (!isProvider(value)) return;
    setSelectedModel(field === "currentProvider" ? "current" : "candidate", defaultModelIdForProvider(value));
  } else if (field === "currentModelId" || field === "candidateModelId") {
    setSelectedModel(field === "currentModelId" ? "current" : "candidate", value);
  } else if (field === "currentThinkingLevel" || field === "candidateThinkingLevel") {
    if (!setThinkingLevel(field === "currentThinkingLevel" ? "current" : "candidate", value)) return;
  } else if (field === "currentFastMode" || field === "candidateFastMode") {
    if (!setFastMode(field === "currentFastMode" ? "current" : "candidate", value)) return;
  } else if (field === "anthropicWriteMode") {
    state.anthropicWriteMode = value === "1h" ? "1h" : "5m";
  } else {
    return;
  }
  pendingFocusId = `select-${field}`;
  render();
}

type SelectOption = { value: string; label: string };

// Native <select> popups can't be themed (macOS Chrome renders the OS menu), so
// we render a custom listbox — the same pattern the dari-frontend uses (a styled
// trigger + popover) but in vanilla TS.
function customSelect(field: string, options: SelectOption[], selectedValue: string, ariaLabel: string): string {
  const selected = options.find((option) => option.value === selectedValue) ?? options[0];
  const items = options
    .map(
      (option) => `
        <button
          type="button"
          class="select-option"
          role="option"
          tabindex="-1"
          data-value="${escapeHtml(option.value)}"
          aria-selected="${option.value === selectedValue}"
        >${escapeHtml(option.label)}</button>`
    )
    .join("");
  return `
    <div class="select" data-select="${escapeHtml(field)}">
      <button id="select-${escapeHtml(field)}" type="button" class="select-trigger" aria-haspopup="listbox" aria-expanded="false" aria-label="${escapeHtml(ariaLabel)}">
        <span class="select-value">${escapeHtml(selected?.label ?? "")}</span>
        <svg class="select-chevron" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </button>
      <div class="select-menu" role="listbox" aria-label="${escapeHtml(ariaLabel)}" hidden>${items}</div>
    </div>
  `;
}

function bindCustomSelects(): void {
  ensureGlobalSelectListeners();
  app.querySelectorAll<HTMLElement>(".select").forEach((root) => {
    const field = root.dataset.select;
    const trigger = root.querySelector<HTMLButtonElement>(".select-trigger");
    const menu = root.querySelector<HTMLElement>(".select-menu");
    if (!field || !trigger || !menu) return;

    trigger.addEventListener("click", (event) => {
      event.stopPropagation();
      const willOpen = menu.hidden;
      closeAllSelects();
      if (willOpen) openSelect(trigger, menu);
    });

    trigger.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        closeAllSelects();
        openSelect(trigger, menu);
      }
    });

    menu.querySelectorAll<HTMLButtonElement>(".select-option").forEach((option) => {
      option.addEventListener("click", (event) => {
        event.stopPropagation();
        closeAllSelects();
        commitSelect(field, option.dataset.value ?? "");
      });
    });

    menu.addEventListener("keydown", (event) => handleSelectMenuKeydown(event, trigger, menu, field));
  });
}

function ensureGlobalSelectListeners(): void {
  if (globalSelectListenersBound) return;
  globalSelectListenersBound = true;
  document.addEventListener("click", (event) => {
    if (event.target instanceof Element && event.target.closest(".select")) return;
    closeAllSelects();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeAllSelects();
  });
  // Keep the open menu glued to its trigger as the page/panel scrolls (a fixed
  // popover would otherwise detach). Reposition rather than close, so a
  // focus-induced scroll on open doesn't immediately dismiss the menu.
  window.addEventListener("scroll", repositionOpenSelect, true);
  window.addEventListener("resize", repositionOpenSelect);
}

function positionSelectMenu(trigger: HTMLElement, menu: HTMLElement): void {
  const rect = trigger.getBoundingClientRect();
  menu.style.left = `${rect.left}px`;
  menu.style.width = `${rect.width}px`;
  const menuHeight = menu.offsetHeight;
  const spaceBelow = window.innerHeight - rect.bottom;
  if (spaceBelow < menuHeight + 8 && rect.top > menuHeight + 8) {
    menu.style.top = `${rect.top - menuHeight - 4}px`;
  } else {
    menu.style.top = `${rect.bottom + 4}px`;
  }
}

function repositionOpenSelect(): void {
  if (openSelectRef) positionSelectMenu(openSelectRef.trigger, openSelectRef.menu);
}

function openSelect(trigger: HTMLElement, menu: HTMLElement): void {
  menu.hidden = false;
  trigger.setAttribute("aria-expanded", "true");
  openSelectRef = { trigger, menu };
  positionSelectMenu(trigger, menu);
  const active =
    menu.querySelector<HTMLElement>('[aria-selected="true"]') ?? menu.querySelector<HTMLElement>(".select-option");
  active?.focus({ preventScroll: true });
}

function closeAllSelects(): void {
  openSelectRef = null;
  app.querySelectorAll<HTMLElement>(".select-menu").forEach((menu) => {
    if (menu.hidden) return;
    menu.hidden = true;
    menu.removeAttribute("style");
    menu.parentElement?.querySelector(".select-trigger")?.setAttribute("aria-expanded", "false");
  });
}

function handleSelectMenuKeydown(event: KeyboardEvent, trigger: HTMLElement, menu: HTMLElement, field: string): void {
  const options = Array.from(menu.querySelectorAll<HTMLButtonElement>(".select-option"));
  const index = options.indexOf(document.activeElement as HTMLButtonElement);
  if (event.key === "ArrowDown") {
    event.preventDefault();
    options[Math.min(options.length - 1, index + 1)]?.focus({ preventScroll: true });
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    options[Math.max(0, index - 1)]?.focus({ preventScroll: true });
  } else if (event.key === "Home") {
    event.preventDefault();
    options[0]?.focus({ preventScroll: true });
  } else if (event.key === "End") {
    event.preventDefault();
    options[options.length - 1]?.focus({ preventScroll: true });
  } else if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    closeAllSelects();
    commitSelect(field, options[index]?.dataset.value ?? "");
  } else if (event.key === "Escape" || event.key === "Tab") {
    closeAllSelects();
    trigger.focus();
  }
}

function hitPctField(side: "current" | "candidate"): string {
  const rate = side === "current" ? state.currentHitRate : state.candidateHitRate;
  const field = side === "current" ? "currentHitPct" : "candidateHitPct";
  const label = side === "current" ? "Current" : "Candidate";
  return `
    <span class="field hit-pct">
      <input id="${side}-hit-input" data-field="${field}" type="number" min="0" max="100" step="1" value="${Math.round(rate * 100)}" aria-label="${label} cache hit probability percent" />
      <span class="unit">%</span>
    </span>
  `;
}

// Keep the typed % field and the slider in sync without clobbering whichever the
// user is actively editing.
function syncHitNumber(side: "current" | "candidate"): void {
  const input = document.getElementById(`${side}-hit-input`) as HTMLInputElement | null;
  if (!input || document.activeElement === input) return;
  const rate = side === "current" ? state.currentHitRate : state.candidateHitRate;
  input.value = String(Math.round(rate * 100));
}

function syncHitSlider(side: "current" | "candidate"): void {
  const slider = document.getElementById(`${side}-hit-slider`) as HTMLInputElement | null;
  if (!slider) return;
  const rate = side === "current" ? state.currentHitRate : state.candidateHitRate;
  slider.value = String(rate);
  slider.style.setProperty("--range-pct", `${Math.round(rate * 100)}%`);
}

function clampPct(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, value));
}

function updateRateField(field: string, value: number): void {
  const [side, rate] = field.split(".");
  if ((side !== "current" && side !== "candidate") || !rate) return;
  const pricing = side === "current" ? state.currentPricing : state.candidatePricing;
  if (
    rate === "input" ||
    rate === "cachedInput" ||
    rate === "output" ||
    rate === "cacheWrite" ||
    rate === "cacheWrite5m" ||
    rate === "cacheWrite1h"
  ) {
    pricing[rate] = Number.isFinite(value) ? value : 0;
  }
}

function updateTokenShapeField(field: string, value: number): boolean {
  const [shapeName, key] = field.split(".");
  if ((shapeName !== "currentShape" && shapeName !== "candidateShape") || !isTokenShapeKey(key)) return false;
  const shape = shapeName === "currentShape" ? state.currentShape : state.candidateShape;
  shape[key] = Number.isFinite(value) ? value : 0;
  return true;
}

async function copyEmbed(event: Event): Promise<void> {
  const button = event.currentTarget as HTMLButtonElement;
  const scenario = scenarioFromState();
  const attrs: Array<[string, string | number]> = [
    ["current-model", scenario.currentModelId],
    ["candidate-model", scenario.candidateModelId],
    ["current-thinking-level", state.currentThinkingLevel],
    ["candidate-thinking-level", state.candidateThinkingLevel],
    ["current-fast-mode", String(state.currentFastMode)],
    ["candidate-fast-mode", String(state.candidateFastMode)],
    ["branch-prefix-tokens", scenario.branchPrefixTokens],
    ["current-new-input-tokens", scenario.currentShape.newInputTokensPerTurn],
    ["current-output-tokens", scenario.currentShape.billedOutputTokensPerTurn],
    ["current-assistant-tokens", scenario.currentShape.serializedAssistantTokensPerTurn],
    ["candidate-new-input-tokens", scenario.candidateShape.newInputTokensPerTurn],
    ["candidate-output-tokens", scenario.candidateShape.billedOutputTokensPerTurn],
    ["candidate-assistant-tokens", scenario.candidateShape.serializedAssistantTokensPerTurn],
    ["turns", scenario.turns],
    ["token-axis-max", scenario.tokenAxisMax],
    ["chart-basis", scenario.chartBasis],
    ["current-hit-rate", scenario.currentHitRate],
    ["candidate-hit-rate", scenario.candidateHitRate],
    ["anthropic-write-mode", scenario.anthropicWriteMode],
    ...pricingEmbedAttrs("current", state.currentPricing),
    ...pricingEmbedAttrs("candidate", state.candidatePricing)
  ];
  const attrLines = attrs.map(([name, value]) => `  ${name}="${escapeHtml(String(value))}"`).join("\n");
  const snippet = `<script type="module" src="/path/to/dari-cache-cost-widget.js"></script>
<dari-cache-cost-curve
${attrLines}>
</dari-cache-cost-curve>`;
  let label = "Embed Copied";
  try {
    await navigator.clipboard.writeText(snippet);
  } catch {
    label = "Copy Failed";
  }
  // Confirm in the button label itself; restore the default once the pointer
  // leaves (or focus is lost), rather than showing a separate status line.
  button.textContent = label;
  const revert = (): void => {
    button.textContent = "Copy Embed";
    button.removeEventListener("mouseleave", revert);
    button.removeEventListener("blur", revert);
  };
  button.addEventListener("mouseleave", revert);
  button.addEventListener("blur", revert);
}

function pricingEmbedAttrs(
  side: "current" | "candidate",
  pricing: ModelPreset["pricing"]
): Array<[string, string | number]> {
  const attrs: Array<[string, string | number]> = [
    [`${side}-input-rate`, pricing.input],
    [`${side}-cached-input-rate`, pricing.cachedInput],
    [`${side}-output-rate`, pricing.output]
  ];
  if (pricing.cacheWrite !== undefined) attrs.push([`${side}-cache-write-rate`, pricing.cacheWrite]);
  if (pricing.cacheWrite5m !== undefined) attrs.push([`${side}-cache-write-5m-rate`, pricing.cacheWrite5m]);
  if (pricing.cacheWrite1h !== undefined) attrs.push([`${side}-cache-write-1h-rate`, pricing.cacheWrite1h]);
  return attrs;
}

function scenarioFromState(): ScenarioInput {
  return {
    currentModelId: state.currentModelId,
    candidateModelId: state.candidateModelId,
    branchPrefixTokens: state.branchPrefixTokens,
    currentShape: { ...state.currentShape },
    candidateShape: { ...state.candidateShape },
    turns: state.turns,
    tokenAxisMax: state.tokenAxisMax,
    chartBasis: state.chartBasis,
    currentHitRate: state.currentHitRate,
    candidateHitRate: state.candidateHitRate,
    anthropicWriteMode: state.anthropicWriteMode
  };
}

function renderRateInputs(
  side: "current" | "candidate",
  title: string,
  pricing: ModelPreset["pricing"],
  provider: Provider
): string {
  const cacheWriteRows =
    provider === "anthropic"
      ? `
      ${rateInput(`${side}.cacheWrite5m`, "5m Write", pricing.cacheWrite5m ?? pricing.input)}
      ${rateInput(`${side}.cacheWrite1h`, "1h Write", pricing.cacheWrite1h ?? pricing.input)}`
      : pricing.cacheWrite !== undefined
        ? rateInput(`${side}.cacheWrite`, "Cache Write", pricing.cacheWrite)
        : disabledRateInput("Cache Write");
  return `
    <fieldset>
      <legend>${title}</legend>
      ${rateInput(`${side}.input`, "Input", pricing.input)}
      ${rateInput(`${side}.cachedInput`, "Cached Input", pricing.cachedInput)}
      ${rateInput(`${side}.output`, "Output", pricing.output)}
      ${cacheWriteRows}
    </fieldset>
  `;
}

function rateInput(field: string, label: string, value: number): string {
  return `
    <label class="rate-row">
      <span>${label}</span>
      ${numberField(field, value, { min: 0, step: 0.001, unit: "$/M", compact: true })}
    </label>
  `;
}

function disabledRateInput(label: string): string {
  return `
    <label class="rate-row rate-row-disabled" aria-disabled="true">
      <span>${label}</span>
      <div class="field field-compact field-disabled">
        <input type="text" value="Not Used" disabled />
      </div>
    </label>
  `;
}

type NumberFieldOptions = {
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  compact?: boolean;
};

function numberField(field: string, value: number, options: NumberFieldOptions = {}): string {
  const attrs = [
    `data-field="${field}"`,
    `type="number"`,
    options.min !== undefined ? `min="${options.min}"` : "",
    options.max !== undefined ? `max="${options.max}"` : "",
    options.step !== undefined ? `step="${options.step}"` : "",
    `value="${value}"`
  ]
    .filter(Boolean)
    .join(" ");
  const unit = options.unit ? `<span class="unit">${escapeHtml(options.unit)}</span>` : "";
  const className = options.compact ? "field field-compact" : "field";
  return `<div class="${className}"><input ${attrs} />${unit}</div>`;
}

function isNumericScenarioField(field: string): field is "turns" | "tokenAxisMax" | "branchPrefixTokens" {
  return field === "turns" || field === "tokenAxisMax" || field === "branchPrefixTokens";
}

function isTokenShapeKey(value: string): value is keyof TokenShape {
  return (
    value === "newInputTokensPerTurn" ||
    value === "billedOutputTokensPerTurn" ||
    value === "serializedAssistantTokensPerTurn"
  );
}

function isControlTab(value: string | undefined): value is ControlTab {
  return CONTROL_TABS.some((tab) => tab.id === value);
}

function isProvider(value: string): value is Provider {
  return PROVIDER_OPTIONS.some((provider) => provider.id === value);
}

function isChartBasis(value: string | undefined): value is ChartBasis {
  return value === "turns" || value === "tokens";
}

function initialState(): AppState {
  const currentModel = modelById(DEFAULT_SCENARIO.currentModelId);
  const candidateModel = modelById(DEFAULT_SCENARIO.candidateModelId);
  return {
    ...DEFAULT_SCENARIO,
    currentShape: { ...DEFAULT_SCENARIO.currentShape },
    candidateShape: { ...DEFAULT_SCENARIO.candidateShape },
    currentPricing: pricingForModel(currentModel.id),
    candidatePricing: pricingForModel(candidateModel.id),
    currentThinkingLevel: currentModel.defaultThinkingLevel,
    candidateThinkingLevel: candidateModel.defaultThinkingLevel,
    currentFastMode: false,
    candidateFastMode: false,
    controlTab: "models"
  };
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

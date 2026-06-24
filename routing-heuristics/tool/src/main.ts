import "./styles.css";

import { renderCurveChart, renderSummary } from "./chart";
import { calculateScenario, DEFAULT_SCENARIO, formatTokens, formatUsd } from "./core/calculator";
import {
  clonePreset,
  defaultCacheHitProbabilityForModel,
  defaultModelIdForProvider,
  modelById,
  modelsForProvider
} from "./core/pricing";
import type { CostBucket, CurveResult, ModelPreset, Provider, ScenarioInput } from "./core/types";
import { estimateMessagesTokens, parseUsagePayload } from "./core/usage-import";

const SAMPLE_FILES = [
  {
    label: "OpenAI Chat",
    path: "/samples/openai-chat-cached.json"
  },
  {
    label: "OpenAI Multi-Turn",
    path: "/samples/openai-multiturn-conversation.json"
  },
  {
    label: "OpenRouter Chat",
    path: "/samples/openrouter-chat-cached.json"
  },
  {
    label: "OpenRouter Multi-Turn",
    path: "/samples/openrouter-multiturn-conversation.json"
  },
  {
    label: "Baseten Chat",
    path: "/samples/baseten-chat-cached.json"
  },
  {
    label: "Anthropic Messages",
    path: "/samples/anthropic-messages-cache.json"
  }
];

type ControlTab = "models" | "shape" | "assumptions" | "telemetry";

const CONTROL_TABS: Array<{ id: ControlTab; label: string }> = [
  { id: "models", label: "Models" },
  { id: "shape", label: "Shape" },
  { id: "assumptions", label: "Assumptions" },
  { id: "telemetry", label: "Telemetry" }
];

const PROVIDER_OPTIONS: Array<{ id: Provider; label: string }> = [
  { id: "openai", label: "OpenAI" },
  { id: "anthropic", label: "Anthropic" },
  { id: "baseten", label: "Baseten" }
];

type AppState = ScenarioInput & {
  currentPricing: ModelPreset["pricing"];
  candidatePricing: ModelPreset["pricing"];
  usageJson: string;
  importStatus: string;
  controlTab: ControlTab;
};

const root = document.querySelector<HTMLElement>("#app");
if (!root) throw new Error("Missing #app root.");
const app: HTMLElement = root;

let state: AppState = {
  ...DEFAULT_SCENARIO,
  currentPricing: clonePreset(DEFAULT_SCENARIO.currentModelId).pricing,
  candidatePricing: clonePreset(DEFAULT_SCENARIO.candidateModelId).pricing,
  usageJson: "",
  importStatus: "Paste an OpenAI-compatible response, OpenRouter response, or Anthropic Messages response.",
  controlTab: "models"
};

let pendingFocusId: string | null = null;
let globalSelectListenersBound = false;
let openSelectRef: { trigger: HTMLElement; menu: HTMLElement } | null = null;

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
  restorePendingFocus();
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
    assumptions: renderAssumptionControls(result.warnings),
    telemetry: renderImportPanel()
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
        ${renderRateInputs("current", "Current Rates", state.currentPricing)}
        ${renderRateInputs("candidate", "Candidate Rates", state.candidatePricing)}
      </div>
    </section>
  `;
}

function renderProviderModelSelector(side: "current" | "candidate", title: string, modelId: string): string {
  const provider = modelById(modelId).provider;
  return `
    <fieldset class="model-selector">
      <legend>${title}</legend>
      <div class="model-select-row">
        <label>
          <span>Provider</span>
          ${customSelect(
            `${side}Provider`,
            PROVIDER_OPTIONS.map((option) => ({ value: option.id, label: option.label })),
            provider,
            `${title} provider`
          )}
        </label>
        <label>
          <span>Model</span>
          ${customSelect(
            `${side}ModelId`,
            modelsForProvider(provider).map((model) => ({ value: model.id, label: modelShortLabel(model) })),
            modelId,
            `${title} model`
          )}
        </label>
      </div>
    </fieldset>
  `;
}

function renderTokenControls(): string {
  return `
    <section class="panel-section">
      <h2>Conversation Shape</h2>
      <label>
        <span>Cached Prefix Tokens</span>
        ${numberField("stablePrefixTokens", state.stablePrefixTokens, { min: 0, step: 128, unit: "tok" })}
      </label>
      <label>
        <span>New Input Tokens Per Turn</span>
        ${numberField("newInputTokensPerTurn", state.newInputTokensPerTurn, { min: 0, step: 100, unit: "tok" })}
      </label>
      <label>
        <span>Billed Output Tokens Per Turn</span>
        ${numberField("outputTokensPerTurn", state.outputTokensPerTurn, { min: 0, step: 100, unit: "tok" })}
      </label>
      <label>
        <span>Serialized Assistant Tokens Per Turn</span>
        ${numberField("assistantTokensPerTurn", state.assistantTokensPerTurn, { min: 0, step: 100, unit: "tok" })}
      </label>
      <label>
        <span>Future Turns</span>
        ${numberField("turns", state.turns, { min: 1, max: 48, step: 1, unit: "turns" })}
      </label>
    </section>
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
        <span>Anthropic Write TTL</span>
        ${customSelect(
          "anthropicWriteMode",
          [
            { value: "5m", label: "5m Write" },
            { value: "1h", label: "1h Write" }
          ],
          state.anthropicWriteMode,
          "Anthropic write TTL"
        )}
      </label>
      <label>
        <span>Cache Expires After Turn</span>
        ${customSelect(
          "cacheExpiresAfterTurn",
          [
            { value: "", label: "No Expiry In Horizon" },
            { value: "1", label: "After Turn 1" },
            { value: "3", label: "After Turn 3" },
            { value: "6", label: "After Turn 6" }
          ],
          state.cacheExpiresAfterTurn === null ? "" : String(state.cacheExpiresAfterTurn),
          "Cache expiry"
        )}
      </label>
      <ul class="warning-list">
        ${warnings.map((warning) => `<li>${escapeHtml(warning)}</li>`).join("")}
      </ul>
    </section>
  `;
}

function renderImportPanel(): string {
  return `
    <section class="panel-section">
      <h2>Telemetry Import</h2>
      <div class="sample-buttons">
        ${SAMPLE_FILES.map((sample) => `<button type="button" data-sample="${sample.path}">${sample.label}</button>`).join("")}
      </div>
      <label>
        <span>Usage JSON</span>
        <textarea data-field="usageJson" rows="9" spellcheck="false">${escapeHtml(state.usageJson)}</textarea>
      </label>
      <div class="button-row">
        <button class="primary-button" type="button" data-action="import-usage">Import Usage</button>
        <button class="secondary-button" type="button" data-action="reset">Reset</button>
      </div>
      <p class="status-text">${escapeHtml(state.importStatus)}</p>
    </section>
  `;
}

function renderCostBreakdown(result: CurveResult): string {
  // On the first turn the candidate cache is always cold, so "Switch Then Warm"
  // and "Always Cold" are identical here — collapse them into one row.
  const rows: Array<[string, CostBucket]> = [
    ["Stay Cached", result.firstTurn.stay],
    ["Switch (Cold Start)", result.firstTurn.switchCold],
    ["No Cache", result.firstTurn.noCache],
    ["Partial Hit", result.firstTurn.partialHit]
  ];
  return `
    <section class="breakdown">
      <div>
        <h2>First-Turn Breakdown</h2>
        <p>Token counts are probability-weighted expected values, with cached tokens treated as a subset of input tokens.</p>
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
      <button class="secondary-button" type="button" data-action="copy-embed">Copy Embed</button>
    </div>
    <div id="chart-slot">${renderCurveChart(result)}</div>
    ${renderResultDetails(result)}
  `;
}

function subtitleText(): string {
  return `Projected cumulative cost across ${state.turns} future turns.`;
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
  const chartSlot = document.getElementById("chart-slot");
  if (chartSlot) chartSlot.innerHTML = renderCurveChart(result);
  const details = document.getElementById("result-details");
  if (details) details.innerHTML = renderResultDetailsInner(result);
  const subtitle = document.getElementById("visual-subtitle");
  if (subtitle) subtitle.textContent = subtitleText();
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

  app.querySelector<HTMLButtonElement>('[data-action="import-usage"]')?.addEventListener("click", importUsage);
  app.querySelector<HTMLButtonElement>('[data-action="reset"]')?.addEventListener("click", () => {
    state = {
      ...DEFAULT_SCENARIO,
      currentPricing: clonePreset(DEFAULT_SCENARIO.currentModelId).pricing,
      candidatePricing: clonePreset(DEFAULT_SCENARIO.candidateModelId).pricing,
      usageJson: "",
      importStatus: "Reset to the default OpenAI to Anthropic switch scenario.",
      controlTab: "models"
    };
    render();
  });
  app.querySelector<HTMLButtonElement>('[data-action="copy-embed"]')?.addEventListener("click", copyEmbed);
  app.querySelectorAll<HTMLButtonElement>("[data-sample]").forEach((button) => {
    button.addEventListener("click", async () => {
      const path = button.dataset.sample;
      if (!path) return;
      const response = await fetch(path);
      state.usageJson = JSON.stringify(await response.json(), null, 2);
      state.importStatus = `Loaded ${button.textContent ?? "sample"} sample. Import it to apply observed usage.`;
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

  if (field === "usageJson") {
    state.usageJson = input.value;
    return;
  }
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
  updateRateField(field, Number(input.value));
  scheduleVisualUpdate();
}

function setSelectedModel(side: "current" | "candidate", modelId: string): void {
  const selected = clonePreset(modelId);
  if (side === "current") {
    state.currentModelId = selected.id;
    state.currentPricing = selected.pricing;
    state.currentHitRate = defaultCacheHitProbabilityForModel(selected.id);
  } else {
    state.candidateModelId = selected.id;
    state.candidatePricing = selected.pricing;
    state.candidateHitRate = defaultCacheHitProbabilityForModel(selected.id);
  }
}

function commitSelect(field: string, value: string): void {
  if (field === "currentProvider" || field === "candidateProvider") {
    if (!isProvider(value)) return;
    setSelectedModel(field === "currentProvider" ? "current" : "candidate", defaultModelIdForProvider(value));
  } else if (field === "currentModelId" || field === "candidateModelId") {
    setSelectedModel(field === "currentModelId" ? "current" : "candidate", value);
  } else if (field === "cacheExpiresAfterTurn") {
    state.cacheExpiresAfterTurn = value === "" ? null : Number(value);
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
  if (rate === "input" || rate === "cachedInput" || rate === "output" || rate === "cacheWrite5m" || rate === "cacheWrite1h") {
    pricing[rate] = Number.isFinite(value) ? value : 0;
  }
}

function importUsage(): void {
  try {
    const usage = parseUsagePayload(state.usageJson);
    const estimatedMessages = estimateMessagesTokens(state.usageJson);
    const promptTokens = usage.promptTokens ?? estimatedMessages ?? state.stablePrefixTokens;
    const observedCachedTokens = usage.cachedTokens ?? usage.cacheReadTokens;
    const cachedTokens = observedCachedTokens ?? 0;
    const completionTokens = usage.completionTokens ?? state.outputTokensPerTurn;
    state.stablePrefixTokens = Math.max(0, cachedTokens || Math.max(0, promptTokens - state.newInputTokensPerTurn));
    state.outputTokensPerTurn = completionTokens;
    state.assistantTokensPerTurn = completionTokens;
    if (observedCachedTokens !== undefined) {
      state.currentHitRate = cachedTokens > 0 ? 1 : 0;
    }
    state.importStatus = `Imported ${usage.rawFormat}: ${formatTokens(promptTokens)} prompt tokens, ${formatTokens(cachedTokens)} cached tokens.`;
    render();
  } catch (error) {
    state.importStatus = error instanceof Error ? error.message : "Could not import usage.";
    render();
  }
}

async function copyEmbed(): Promise<void> {
  const scenario = scenarioFromState();
  const snippet = `<script type="module" src="/path/to/dari-cache-cost-widget.js"></script>
<dari-cache-cost-curve
  current-model="${scenario.currentModelId}"
  candidate-model="${scenario.candidateModelId}"
  stable-prefix-tokens="${scenario.stablePrefixTokens}"
  new-input-tokens="${scenario.newInputTokensPerTurn}"
  output-tokens="${scenario.outputTokensPerTurn}"
  assistant-tokens="${scenario.assistantTokensPerTurn}"
  turns="${scenario.turns}"
  current-hit-rate="${scenario.currentHitRate}"
  candidate-hit-rate="${scenario.candidateHitRate}">
</dari-cache-cost-curve>`;
  try {
    await navigator.clipboard.writeText(snippet);
    state.importStatus = "Embed snippet copied to clipboard.";
  } catch {
    state.importStatus = "Clipboard permission failed. Use the Embed Demo page for the same snippet shape.";
  }
  render();
}

function scenarioFromState(): ScenarioInput {
  return {
    currentModelId: state.currentModelId,
    candidateModelId: state.candidateModelId,
    stablePrefixTokens: state.stablePrefixTokens,
    newInputTokensPerTurn: state.newInputTokensPerTurn,
    outputTokensPerTurn: state.outputTokensPerTurn,
    assistantTokensPerTurn: state.assistantTokensPerTurn,
    turns: state.turns,
    currentHitRate: state.currentHitRate,
    candidateHitRate: state.candidateHitRate,
    cacheExpiresAfterTurn: state.cacheExpiresAfterTurn,
    anthropicWriteMode: state.anthropicWriteMode
  };
}

function renderRateInputs(side: "current" | "candidate", title: string, pricing: ModelPreset["pricing"]): string {
  return `
    <fieldset>
      <legend>${title}</legend>
      ${rateInput(`${side}.input`, "Input", pricing.input)}
      ${rateInput(`${side}.cachedInput`, "Cached", pricing.cachedInput)}
      ${rateInput(`${side}.output`, "Output", pricing.output)}
      ${rateInput(`${side}.cacheWrite5m`, "5m Write", pricing.cacheWrite5m ?? pricing.input)}
      ${rateInput(`${side}.cacheWrite1h`, "1h Write", pricing.cacheWrite1h ?? pricing.input)}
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

// The provider already has its own selector, so drop the redundant provider
// prefix (e.g. "OpenAI GPT-5.4" -> "GPT-5.4") from the model dropdown.
function modelShortLabel(model: ModelPreset): string {
  const provider = PROVIDER_OPTIONS.find((option) => option.id === model.provider);
  if (!provider) return model.label;
  const prefix = `${provider.label} `;
  return model.label.startsWith(prefix) ? model.label.slice(prefix.length) : model.label;
}

function isNumericScenarioField(
  field: string
): field is "stablePrefixTokens" | "newInputTokensPerTurn" | "outputTokensPerTurn" | "assistantTokensPerTurn" | "turns" {
  return (
    field === "stablePrefixTokens" ||
    field === "newInputTokensPerTurn" ||
    field === "outputTokensPerTurn" ||
    field === "assistantTokensPerTurn" ||
    field === "turns"
  );
}

function isControlTab(value: string | undefined): value is ControlTab {
  return CONTROL_TABS.some((tab) => tab.id === value);
}

function isProvider(value: string): value is Provider {
  return PROVIDER_OPTIONS.some((provider) => provider.id === value);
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

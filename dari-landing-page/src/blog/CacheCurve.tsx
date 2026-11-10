import { type CSSProperties, createElement, useEffect, useState } from "react";
import catalog from "../../../dari-backend/config/router-model-catalog.json";

// The cache-cost curve's embeddable widget, deployed next to the site at /cache-cost-curve/.
const WIDGET_SRC = "/cache-cost-curve/assets/dari-cache-cost-widget.js";
// Providers the calculator models; other catalog models can't be charted.
const CHARTED_PROVIDERS = new Set(["openai", "anthropic", "fireworks", "meta"]);

type CatalogModel = { id: string; display_name: string; default_provider: string; deprecated?: boolean };

const MODELS = (catalog.models as CatalogModel[]).filter(
  (model) => !model.deprecated && CHARTED_PROVIDERS.has(model.default_provider),
);
const PREFIXES = [20_000, 50_000, 100_000, 200_000];
const TURNS = [5, 12, 30];

const THEME = {
  "--dcc-ink": "#ededed",
  "--dcc-muted": "#b9b9bd",
  "--dcc-faint": "#808087",
  "--dcc-bg": "#141415",
  "--dcc-panel": "#19191a",
  "--dcc-rule": "rgba(255, 255, 255, 0.12)",
  "--dcc-rule-strong": "rgba(255, 255, 255, 0.22)",
  "--dcc-accent": "#8ee6bd",
  "--dcc-font": '"Geist Mono", monospace',
} as CSSProperties;

let widget: Promise<void> | undefined;

function loadWidget(): Promise<void> {
  widget ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.type = "module";
    script.src = WIDGET_SRC;
    script.onload = () => resolve();
    script.onerror = () => reject(new Error(`Failed to load ${WIDGET_SRC}`));
    document.head.append(script);
  });
  return widget;
}

function Choice<T extends number>({
  label,
  options,
  value,
  format,
  onChange,
}: {
  label: string;
  options: T[];
  value: T;
  format: (option: T) => string;
  onChange: (option: T) => void;
}) {
  return (
    <div className="cache-curve-field" role="group" aria-label={label}>
      <span>{label}</span>
      <div className="cache-curve-segmented">
        {options.map((option) => (
          <button key={option} type="button" aria-pressed={option === value} onClick={() => onChange(option)}>
            {format(option)}
          </button>
        ))}
      </div>
    </div>
  );
}

function ModelSelect({ label, value, onChange }: { label: string; value: string; onChange: (id: string) => void }) {
  return (
    <label className="cache-curve-field">
      <span>{label}</span>
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        {MODELS.map((model) => (
          <option key={model.id} value={model.id}>
            {model.display_name}
          </option>
        ))}
      </select>
    </label>
  );
}

/** The cache-cost curve inside a blog post, with the inputs a reader is most likely to change. */
export function CacheCurve() {
  const [current, setCurrent] = useState("openai/gpt-6.1-sol");
  const [candidate, setCandidate] = useState("deepseek-ai/DeepSeek-V4.1-Flash-1017");
  const [prefix, setPrefix] = useState(200_000);
  const [turns, setTurns] = useState(12);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    loadWidget().catch(() => setFailed(true));
  }, []);

  return (
    <figure className="cache-curve">
      <div className="cache-curve-controls">
        <ModelSelect label="Current Model" value={current} onChange={setCurrent} />
        <ModelSelect label="Switch To" value={candidate} onChange={setCandidate} />
        <Choice label="Conversation So Far" options={PREFIXES} value={prefix} format={(n) => `${n / 1000}K`} onChange={setPrefix} />
        <Choice label="Future Turns" options={TURNS} value={turns} format={String} onChange={setTurns} />
      </div>
      {failed ? (
        <p className="cache-curve-fallback">
          The calculator didn't load. <a href="/cache-cost-curve/">Open the cache-cost curve</a>.
        </p>
      ) : (
        createElement("dari-cache-cost-curve", {
          "current-model": current,
          "candidate-model": candidate,
          "branch-prefix-tokens": String(prefix),
          turns: String(turns),
          "chart-basis": "turns",
          style: THEME,
        })
      )}
      <figcaption>
        Cumulative cost of staying on a warm cache versus switching models.{" "}
        <a href="/cache-cost-curve/">Open the full calculator</a> to change every assumption.
      </figcaption>
    </figure>
  );
}

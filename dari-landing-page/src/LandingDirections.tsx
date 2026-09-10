import { useEffect, useRef, useState } from "react";
import "./landing-directions.css";
import { Nav } from "./components/SiteNav";

const headline = "Run More Agents. Spend The Same.";
const sub = "Model selection informed by your agent’s task, benchmark evidence, and cache-aware costs.";
const appUrl = "https://app.dari.dev/login";
const docsUrl = "https://docs.dari.dev";
const selfbenchUrl = "https://github.com/mupt-ai/selfbench";
const routerModelUrl = "https://huggingface.co/dari-ai/router-slm";
const cacheCurveUrl = "https://dari.dev/cache-cost-curve/";
const demoUrl = "https://calendly.com/avyay-dari/30min";
const installCommand = "curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash";

const commands = { "Claude Code": "dari --claude", Codex: "dari --codex", Pi: "dari --pi" } as const;
type Agent = keyof typeof commands;
const agents = Object.keys(commands) as Agent[];

const evals = [
  { id: "nextjs", title: "Next.js Self-Bench", harness: "Pi Agent · 47 Tasks", image: "/benchmarks/nextjs-router.png", alt: "Next.js Self-Bench: Dari Router 70.2% at $1.36 per task, GPT-5.6-sol 70.2% at $3.91.", stat: "−65.2%", label: "Cost Per Task, Same Accuracy", link: ["View Eval", "https://huggingface.co/datasets/dari-ai/nextjs-selfbench"] },
  { id: "snowflake", title: "Snowflake Data-Eng-Bench", harness: "Pi Agent · 103 Tasks", image: "/benchmarks/snowflake-data-eng.png", alt: "Snowflake Data-Eng-Bench: Dari Router 68.0% at $0.91 per task, GPT-5.6-sol 65.0% at $1.20.", stat: "+3.0 pts", label: "Accuracy, 24.3% Lower Cost", link: ["View Eval", "https://github.com/Snowflake-Labs/data-eng-bench"] },
  { id: "terminal", title: "Terminal-Bench 2.1", harness: "Mini-SWE · 89 Tasks", image: "/benchmarks/terminal-bench-2-1.png", alt: "Terminal-Bench 2.1: Dari Router 79.8% at $0.85 per task, published comparison run 80.4% at $4.94.", stat: "−82.8%", label: "Cost Per Task, Within 0.6 Pts", link: ["Read The Post", "/blog/auto-routing-models"] },
] as const;
type Eval = (typeof evals)[number];

function useCommand() {
  const [agent, setAgent] = useState<Agent>("Claude Code");
  const [status, setStatus] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number>();
  const command = commands[agent];
  const text = `${installCommand}\n${command}`;
  useEffect(() => () => window.clearTimeout(timer.current), []);
  function choose(next: Agent) { window.clearTimeout(timer.current); setAgent(next); setStatus("idle"); }
  async function copy() {
    window.clearTimeout(timer.current);
    try {
      if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
      else {
        const input = document.createElement("textarea");
        input.value = text; input.style.cssText = "position:fixed;opacity:0;";
        document.body.appendChild(input);
        const focused = document.activeElement; input.select();
        try { if (!document.execCommand("copy")) throw new Error("copy unavailable"); }
        finally { input.remove(); if (focused instanceof HTMLElement) focused.focus(); }
      }
      setStatus("copied");
      timer.current = window.setTimeout(() => setStatus("idle"), 1800);
    } catch { setStatus("failed"); }
  }
  return { agent, choose, command, status, copy };
}
type Command = ReturnType<typeof useCommand>;

/* Shared pieces --------------------------------------------------------- */
function CommandBlock({ cmd, note = false }: { cmd: Command; note?: boolean }) {
  return (
    <div className="cmd">
      <div className="cmd-tabs" role="group" aria-label="Choose your agent">
        {agents.map((name) => <button key={name} type="button" aria-pressed={cmd.agent === name} onClick={() => cmd.choose(name)}>{name}</button>)}
      </div>
      <div className="cmd-line">
        <div className="cmd-lines">
          <div><span aria-hidden="true">$</span><code className="cmd-install">{installCommand}</code></div>
          <div><span aria-hidden="true">$</span><code>{cmd.command}</code></div>
        </div>
        <button
          type="button"
          className="cmd-copy"
          onClick={cmd.copy}
          aria-label={cmd.status === "copied" ? "Copied install commands" : `Copy install and ${cmd.command}`}
          title={cmd.status === "failed" ? "Copy failed" : cmd.status === "copied" ? "Copied" : "Copy commands"}
          aria-live="polite"
        >
          {cmd.status === "copied" ? (
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4L19 6" /></svg>
          ) : (
            <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="1" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
          )}
        </button>
      </div>
      {note ? <p className="cmd-note">Use Dari Router in the tools you already use.</p> : null}
    </div>
  );
}

function Chart({ backdrop = false }: { backdrop?: boolean }) {
  const [id, setId] = useState<Eval["id"]>("nextjs");
  const active = evals.find((e) => e.id === id) ?? evals[0];
  return (
    <section className={`chart ${backdrop ? "has-backdrop" : ""}`} id="evals">
      <div className="wrap">
        <div className="panel">
          <div className="panel-tabs" role="tablist" aria-label="Choose a benchmark">
            {evals.map((e) => (
              <button key={e.id} type="button" role="tab" aria-selected={e.id === active.id} onClick={() => setId(e.id)}>
                <span>{e.title}</span><small>{e.harness}</small>
              </button>
            ))}
          </div>
          <a className="panel-chart" href={active.image} aria-label={`Open the ${active.title} chart`}><img src={active.image} alt={active.alt} /></a>
          <div className="panel-foot" role="tabpanel">
            <strong>{active.stat}</strong><span>{active.label}</span>
            <a href={active.link[1]}>{active.link[0]}</a>
          </div>
        </div>
      </div>
    </section>
  );
}

function CodeTabs({ cmd }: { cmd: Command }) {
  const [tab, setTab] = useState<"cli" | "client">("cli");
  return (
    <div className="code">
      <div className="code-tabs" role="tablist" aria-label="Integration">
        <button type="button" role="tab" aria-selected={tab === "cli"} onClick={() => setTab("cli")}>CLI</button>
        <button type="button" role="tab" aria-selected={tab === "client"} onClick={() => setTab("client")}>Any OpenAI-Compatible Client</button>
      </div>
      <div className="code-body">
        {tab === "cli" ? <CommandBlock cmd={cmd} note /> : (
          <pre><code>{`DARI_BASE_URL="https://routing.dari.dev/v1"
DARI_MODEL="dari/routing"
DARI_API_KEY="dari_..."`}</code></pre>
        )}
      </div>
    </div>
  );
}

function How({ cmd }: { cmd: Command }) {
  return (
    <section className="how" id="how">
      <div className="wrap how-grid">
        <div>
          <h2>One Endpoint. Routing That Follows The Task.</h2>
          <ol className="steps">
            <li><h3>Keep Your Agent</h3><p>Claude Code, Codex, Pi, or any base URL.</p></li>
            <li><h3>Route With Context</h3><p>Dari weighs the task, benchmark evidence, and projected costs.</p></li>
            <li><h3>Choose And Continue</h3><p>The router selects a model and thinking level, and can keep that selection across multiple turns.</p></li>
          </ol>
        </div>
        <CodeTabs cmd={cmd} />
      </div>
    </section>
  );
}

const figSpec = (
  <figure className="fig fig-spec" aria-label="Speculative routing: router and model run in parallel each step; a disagreement switches the next step.">
    <figcaption>Speculative Routing</figcaption>
    <div className="fig-lane"><span>Step</span><b>1</b><b>2</b><b>3</b><b>4</b></div>
    <div className="fig-lane"><span>Model</span><i className="m-large">Large</i><i className="m-large">Large</i><i className="m-small">Small</i><i className="m-small">Small</i></div>
    <div className="fig-lane"><span>Router</span><em>Agree</em><em className="is-diff">Switch</em><em>Agree</em><em>Agree</em></div>
  </figure>
);
const figPolicy = (
  <figure className="fig fig-policy" aria-label="Routing inputs and decisions, not user-configured quality settings.">
    <figcaption>What Informs The Decision</figcaption>
    <div className="fig-row"><span>Task Context</span><b>Conversation And Recent Progress</b></div>
    <div className="fig-row"><span>Benchmark Evidence</span><b>Candidate Eval Results</b></div>
    <div className="fig-row"><span>Projected Cost</span><b>Cache Warmth And Upcoming Turns</b></div>
    <div className="fig-row"><span>Selection</span><b>Model, Thinking Level, And Turn Count</b></div>
  </figure>
);
const figCache = (
  <figure className="fig fig-cache" aria-label="Per-million-token prices, cached versus uncached.">
    <figcaption>Price Per Million Tokens</figcaption>
    <div className="fig-bar"><span>GPT-5.6-sol</span><i style={{ width: "100%" }} /><b>$5.00</b></div>
    <div className="fig-bar"><span>Cache Read</span><i style={{ width: "10%" }} /><b>$0.50</b></div>
    <div className="fig-bar"><span>GLM 5.2</span><i style={{ width: "28%" }} /><b>$1.40</b></div>
    <div className="fig-bar"><span>Cache Read</span><i style={{ width: "2.8%" }} /><b>$0.14</b></div>
  </figure>
);

const features = [
  { title: "The Router Is Not A Bottleneck.", line: "It runs in parallel with the model and switches the next step.", href: "/blog/auto-routing-models", fig: figSpec },
  { title: "Model Selection That Follows The Task.", line: "Dari uses your agent’s context, benchmark results, and projected costs to choose which model to run—and when to switch.", href: docsUrl, fig: figPolicy },
  { title: "Cache-Aware, Not Just Cheap.", line: "Switching mid-loop has a price. The router weighs it.", href: cacheCurveUrl, fig: figCache },
] as const;

function Rows() {
  return (
    <section className="rows">
      <div className="wrap">
        {features.map((f, i) => (
          <article key={f.title} className={`feature ${i % 2 ? "is-flipped" : ""}`}>
            <div><h2>{f.title}</h2><p>{f.line}</p><a href={f.href}>Learn More</a></div>
            {f.fig}
          </article>
        ))}
      </div>
    </section>
  );
}

function Footer() {
  return (
    <footer className="foot">
      <div className="wrap">
        <span className="brand-mono">dari.dev</span>
        <nav aria-label="Footer">
          <a href="/pricing">Pricing</a><a href={docsUrl}>Docs</a><a href={selfbenchUrl}>SelfBench</a><a href={routerModelUrl}>Router Model</a><a href={demoUrl}>Book A Call</a>
        </nav>
      </div>
    </footer>
  );
}

/* Hero ------------------------------------------------------------------ */
function HeroCenter({ cmd }: { cmd: Command }) {
  return (
    <section className="lp-hero is-center">
      <div className="linear-hero-art hero-art-contours" aria-hidden="true">
        <svg viewBox="0 0 1200 560" preserveAspectRatio="none">
          <g>
            {Array.from({ length: 33 }, (_, i) => {
              const y = i * 18 - 8;
              return <path key={i} d={`M-100 ${y - 65} C80 ${y - 65} 120 ${y + 65} 300 ${y + 65} S520 ${y - 65} 700 ${y - 65} S920 ${y + 45} 1100 ${y + 45} S1320 ${y - 65} 1500 ${y - 65}`} />;
            })}
          </g>
        </svg>
      </div>
      <div className="wrap">
        <h1>{headline}</h1>
        <div className="hero-actions">
          <a className="pill" href={routerModelUrl}><span aria-hidden="true">🤗</span>Open-Weight Router Model</a>
          <a className="pill pill-call" href="https://github.com/mupt-ai/dari-router"><svg className="github-mark" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 .297a12 12 0 0 0-3.79 23.385c.6.111.82-.26.82-.577v-2.234c-3.338.726-4.042-1.416-4.042-1.416-.546-1.387-1.333-1.756-1.333-1.756-1.089-.745.083-.73.083-.73 1.205.085 1.84 1.237 1.84 1.237 1.07 1.834 2.807 1.304 3.492.997.108-.776.418-1.305.762-1.605-2.665-.303-5.466-1.332-5.466-5.93 0-1.31.468-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.008-.322 3.3 1.23a11.5 11.5 0 0 1 6.004 0c2.291-1.552 3.297-1.23 3.297-1.23.647 1.653.24 2.873.118 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.803 5.625-5.475 5.922.43.372.823 1.103.823 2.222v3.293c0 .32.216.694.825.576A12.002 12.002 0 0 0 12 .297" /></svg>Router Package</a>
        </div>
        <section className="agent-start" aria-label="Choose your coding agent">
          <CommandBlock cmd={cmd} />
        </section>
      </div>
    </section>
  );
}

export default function LinearLanding() {
  const cmd = useCommand();
  return (
    <div className="ld t-dark v-linear">
      <Nav />
      <main>
        <HeroCenter cmd={cmd} />
        <Chart />
        <Rows />
        <How cmd={cmd} />
      </main>
      <Footer />
    </div>
  );
}

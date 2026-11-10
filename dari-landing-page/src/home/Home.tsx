import { type CSSProperties, Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import type { Benchmark } from "../benchmarks/data";
import { dollars, settingName, settingOf } from "../benchmarks/format";
import { useBenchmarks } from "../benchmarks/live";
import { FooterLinks, SiteHeader } from "./Chrome";
import { Backdrop } from "./Backdrop";
import { CLAUDE_MARK, CODEX_MARK } from "./logos";
import { Plot } from "./Plot";
import { Tanks } from "./Tanks";
import { Underlined } from "./Underlined";
import { Pulses } from "./Pulses";
import "./home.css";

/*
 * The dari.dev home page. A band with the headline beside the install; under it, the facts in a box
 * of three cells; the chart's row; bring your own subscriptions; the open-source stack and the
 * providers and formats in a second box; then the copyright and links beside the ways to start.
 * Thin lines run from the rules down onto each box, and from each box down to the rule under it,
 * and a request travels them.
 */

const LINKS = {
  app: "https://app.dari.dev/login",
  docs: "https://docs.dari.dev",
  call: "https://calendly.com/avyay-dari/30min",
  github: "https://github.com/mupt-ai/dari",
  hf: "https://huggingface.co/dari-ai/router-slm-v2",
  router: "https://github.com/mupt-ai/dari/tree/main/packages/router",
  gateway: "https://github.com/mupt-ai/dari/tree/main/packages/gateway",
  x: "https://x.com/daridotdev",
  selfbench: "https://selfbench.dev",
};

const LABS = ["OpenAI", "Anthropic", "DeepSeek", "Meta", "Z.ai", "xAI", "Moonshot AI"];
const HOSTS = ["Amazon Bedrock", "Microsoft Azure", "OpenRouter", "Vercel AI Gateway"];
const APIS = ["OpenAI Chat Completions", "OpenAI Responses", "Anthropic Messages"];

/**
 * The details rows. One opens at a time, and its list appears under both rows rather than between
 * them, so the rows never move; on desktop it opens into empty space, so the box around it keeps
 * its height. Where the box stacks on narrow screens, the box grows to fit it (home.css).
 */
function Details({ rows }: { rows: { id: string; label: string; body: ReactNode }[] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div className="dc-spec">
      {rows.map((row) => (
        <div className="dc-row" key={row.id}>
          <button type="button" aria-expanded={open === row.id} aria-controls={`dc-${row.id}`} onClick={() => setOpen(open === row.id ? null : row.id)}>
            {row.label}
            <Chevron />
          </button>
        </div>
      ))}
      <div className="dc-panels">
        {rows.map((row) => (
          <p className="dc-panel" id={`dc-${row.id}`} key={row.id} data-open={open === row.id}>
            {row.body}
          </p>
        ))}
      </div>
    </div>
  );
}

/** Names separated by commas; a name never breaks across lines. */
function Names({ items }: { items: string[] }) {
  return (
    <>
      {items.map((x, i) => (
        <Fragment key={x}>
          <span className="dc-name">{x}</span>
          {i < items.length - 1 ? ", " : ""}
        </Fragment>
      ))}
    </>
  );
}

function Chevron() {
  return (
    <svg className="dc-chevron" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
      <path d="M2 3.5 5 6.5 8 3.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
    </svg>
  );
}

/** The script's host gives way to an ellipsis when space runs out; its path always shows. */
const SCRIPT_HOST = "https://raw.githubusercontent.com";
const SCRIPT_PATH = "/mupt-ai/dari/main/install.sh";
const INSTALL = `curl -fsSL ${SCRIPT_HOST}${SCRIPT_PATH} | bash`;
/** A URL in pieces that end at its slashes, so that when the command wraps it breaks there. */
const breakable = (url: string) =>
  url.split(/(?<=\/)(?!\/)/).map((part) => (
    <span className="dc-part" key={part}>
      {part}
    </span>
  ));
/** Each agent's mark: Claude and Codex from Lobe Icons (MIT), OpenCode's from opencode.ai, Pi's from pi.dev. */
const AGENTS = [
  { id: "claude", name: "Claude Code", box: "0 0 24 24", fills: ["#D97757"], paths: [CLAUDE_MARK] },
  { id: "codex", name: "Codex", box: "0 0 24 24", fills: ["url(#dc-codex)"], paths: [CODEX_MARK] },
  {
    id: "opencode",
    name: "OpenCode",
    box: "96 96 320 320",
    fills: ["#5A5858", "#EDEDED"],
    paths: ["M320 224V352H192V224H320Z", "M384 416H128V96H384V416ZM320 160H192V352H320V160Z"],
  },
  {
    id: "pi",
    name: "Pi",
    box: "165 165 470 470",
    fills: ["#F09082", "#4D9ABF", "#F1BE58"],
    paths: ["M165.29 165.29H517.36V400H400V282.65H165.29Z", "M165.29 282.65H282.65V400H400V517.36H282.65V634.72H165.29Z", "M517.36 400H634.72V634.72H517.36Z"],
  },
] as const;


const mod = (k: number, n: number) => ((k % n) + n) % n;

/**
 * `pos` moved so that the benchmark it chose in `before` is still the one chosen in `after`, or, if
 * that one has gone, the one that followed it. The list changes when selfbench.dev answers: a
 * benchmark it has withdrawn drops out, and `pos` wrapped to a shorter list would land elsewhere.
 */
function kept(pos: number, before: Benchmark[], after: Benchmark[]): number {
  if (!before.length || !after.length) return pos;
  const was = mod(pos, before.length);
  const at = after.findIndex((x) => x.id === before[was].id);
  return pos - mod(pos, after.length) + (at >= 0 ? at : was % after.length);
}

/**
 * The benchmark picker: a row of cards that slides to bring the chosen one to the middle, with
 * its neighbours either side. It never ends: `pos` counts steps, so the row keeps going the way you
 * click, and the benchmark shown is `pos` wrapped to the list. Each card's place comes from its
 * distance to the middle, `--d`, so moving `pos` slides every card at once.
 */
function Wheel({ benchmarks, pos, onChange }: { benchmarks: Benchmark[]; pos: number; onChange: (pos: number) => void }) {
  const slots = [-2, -1, 0, 1, 2].map((d) => pos + d);
  const row = useRef<HTMLDivElement>(null);
  // When the keys turn the row, focus follows the chosen card, as tabs do.
  useEffect(() => {
    const el = row.current;
    if (el?.contains(document.activeElement)) el.querySelector<HTMLElement>('[aria-selected="true"]')?.focus({ preventScroll: true });
  }, [pos]);
  return (
    <div
      ref={row}
      className="dc-wheel"
      role="tablist"
      aria-label="Benchmark"
      onKeyDown={(e) => {
        const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (!step) return;
        // The arrows turn the row; they don't scroll the page.
        e.preventDefault();
        onChange(pos + step);
      }}
    >
      {slots.map((k) => {
        const x = benchmarks[mod(k, benchmarks.length)];
        const near = Math.abs(k - pos) <= 1;
        return (
          <button
            key={k}
            type="button"
            role={near ? "tab" : undefined}
            aria-selected={near ? k === pos : undefined}
            aria-hidden={near ? undefined : true}
            tabIndex={k === pos ? 0 : -1}
            data-far={!near}
            style={{ "--d": k - pos } as CSSProperties}
            onClick={() => onChange(k)}
          >
            <img src={x.avatar} width={28} height={28} alt="" />
            <span>
              {x.title}
              <small>{x.tasks} tasks</small>
            </span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * Copies text, and marks it copied only once the copy has worked: through the clipboard, or where
 * that is missing or refused, the older select-and-copy.
 */
function useCopy() {
  const [copied, setCopied] = useState<string | null>(null);
  const copy = async (text: string) => {
    const done = await navigator.clipboard?.writeText(text).then(() => true, () => false);
    if (!done && !copyBySelecting(text)) return;
    setCopied(text);
    window.setTimeout(() => setCopied((c) => (c === text ? null : c)), 1400);
  };
  return { copied, copy };
}

function copyBySelecting(text: string): boolean {
  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  document.body.append(field);
  field.select();
  let done = false;
  try {
    done = document.execCommand("copy");
  } catch {
    done = false;
  }
  field.remove();
  return done;
}

/**
 * The install, as one line you click to copy. When it doesn't fit, the middle of the URL gives way
 * to an ellipsis; the copy is always the full command.
 */
function Install() {
  const { copied, copy } = useCopy();
  return (
    <div className="dc-install dc-cut">
      <button type="button" className="dc-command" title={INSTALL} onClick={() => void copy(INSTALL)}>
        <i aria-hidden="true">$</i>
        <span className="dc-nowrap">curl -fsSL&nbsp;</span>
        <span className="dc-url">{breakable(SCRIPT_HOST)}</span>
        <span>
          {breakable(SCRIPT_PATH)}
          <span className="dc-nowrap">&nbsp;|&nbsp;bash</span>
        </span>
        <em>{copied === INSTALL ? <Check /> : <CopyIcon />}</em>
        <span className="dc-hidden">{copied === INSTALL ? "Copied" : "Copy install command"}</span>
      </button>
      <p className="dc-then">
        {/* Every gap, after "Then run" and between chips, is one fixed width; a comma sits at the
            start of its gap and stays on its chip's line. Lines may break between chips. */}
        <span className="dc-agent">
          Then run<span className="dc-gap" />
        </span>
        {AGENTS.map((a, i) => (
          <Fragment key={a.id}>
            <wbr />
            <span className="dc-agent">
            <button type="button" className="dc-chip" title={`Copy dari ${a.id}`} data-copied={copied === `dari ${a.id}`} onClick={() => void copy(`dari ${a.id}`)}>
              <svg viewBox={a.box} width="12" height="12" aria-label={a.name} role="img">
                {a.id === "codex" && (
                  <linearGradient id="dc-codex" gradientUnits="userSpaceOnUse" x1="12" x2="12" y1="3" y2="21">
                    <stop stopColor="#B1A7FF" />
                    <stop offset=".5" stopColor="#7A9DFF" />
                    <stop offset="1" stopColor="#3941FF" />
                  </linearGradient>
                )}
                {a.paths.map((d, i) => (
                  <path key={d.slice(0, 12)} d={d} fill={a.fills[i]} fillRule="evenodd" />
                ))}
              </svg>
              dari {a.id}
            </button>
            {i < AGENTS.length - 1 && <span className="dc-gap">,</span>}
            </span>
          </Fragment>
        ))}
      </p>
    </div>
  );
}

function CopyIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
      <rect x="4.5" y="4.5" width="7.5" height="7.5" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.2" />
      <path d="M9.5 2.5V2a.5.5 0 0 0-.5-.5H2.5A1 1 0 0 0 1.5 2.5V9a.5.5 0 0 0 .5.5h.5" fill="none" stroke="currentColor" strokeWidth="1.2" />
    </svg>
  );
}

function Check() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
      <path d="M2.5 7.5 5.5 10.5 11.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  );
}

/**
 * The headline over the chart: what Dari saved against the setting the benchmark compares it with,
 * and how its accuracy compares. A benchmark with no such setting, or whose release has dropped
 * it, gets Dari's own result instead, in the same two lines, so the chart under it doesn't move.
 */
function result(b: Benchmark) {
  const dari = settingOf(b, b.dari)!;
  const other = settingOf(b, b.compareTo);
  if (!other) return { cost: `${dari.accuracy.toFixed(1)}% accuracy`, accuracy: `at ${dollars(dari.costPerTask)} per task` };
  const saved = (1 - dari.costPerTask / other.costPerTask) * 100;
  const points = dari.accuracy - other.accuracy;
  const accuracy =
    Math.abs(points) < 0.05 ? "at the same accuracy" : `with ${Math.abs(points).toFixed(1)} points ${points > 0 ? "higher" : "lower"} accuracy`;
  return { cost: `${saved.toFixed(0)}% lower cost per task`, accuracy, against: settingName(other) };
}

/** Where a benchmark's tasks come from, under the section's heading. */
const TASKS_FROM: Record<Benchmark["kind"], string> = {
  repository: "Run on tasks built from the repository's own merged pull requests.",
  group: "Run on tasks built from each repository's own merged pull requests.",
  benchmark: "Run on the public benchmark's own tasks.",
};

export default function Home() {
  const [pos, setPos] = useState(0);
  const benchmarks = useBenchmarks();
  // The list `pos` was last read against: when it changes, `pos` moves with the chosen benchmark.
  const [listed, setListed] = useState(benchmarks);
  if (listed !== benchmarks) {
    setListed(benchmarks);
    setPos(kept(pos, listed, benchmarks));
  }
  // Undefined only if selfbench.dev has withdrawn every benchmark: the section then keeps its
  // heading, with a link to the site in place of the picker and the chart.
  const b: Benchmark | undefined = benchmarks[mod(pos, benchmarks.length)];
  const r = b && result(b);

  return (
    <div className="dc">
      <SiteHeader home />

      <main className="dc-page">
        <Pulses />
        <section className="dc-hero">
          <Backdrop />
          <i className="dc-joint dc-cross" data-at="top" aria-hidden="true" />
          <i className="dc-joint dc-cross" data-at="bottom" aria-hidden="true" />
          <i className="dc-joint dc-tee" aria-hidden="true" />
          <div className="dc-left">
            <h1>
              Model Routing <Underlined text="Done Right" />.
            </h1>
            <p className="dc-lead">
              The coding agent router by <span className="dc-domain">dari.dev</span>
            </p>
          </div>
          <div className="dc-right">
            <Install />
          </div>
        </section>

        <div className="dc-body">
          <i className="dc-joint" data-at="tee" aria-hidden="true" />
          <i className="dc-joint" data-at="right" aria-hidden="true" />
          <article className="dc-box">
            <i className="dc-joint" data-at="out" aria-hidden="true" />
            <div className="dc-stack">
              <div className="dc-facts">
                <p>
                  <strong>Routing without overhead</strong>
                  Model selection runs in parallel with the current turn, so it stays out of your agent's way.
                </p>
                <p>
                  <strong>Keep the harness you use</strong>
                  Drops in behind Claude Code, Codex, OpenCode, Pi and others as one endpoint.
                </p>
                <p>
                  <strong>Cache-aware selection</strong>
                  Each provider's cache is factored into every decision, alongside the agent's context and benchmark scores.
                </p>
              </div>
            </div>
          </article>
        </div>

        <section className="dc-proof" aria-labelledby="dc-proof-title">
          <i className="dc-joint" aria-hidden="true" />
          <div className="dc-left">
            <h2 id="dc-proof-title">How the Router Performs on Real Coding Repositories</h2>
            {b && r ? (
              <>
                <p className="dc-proof-note">{TASKS_FROM[b.kind]}</p>
                <Wheel benchmarks={benchmarks} pos={pos} onChange={setPos} />
              </>
            ) : (
              <p className="dc-proof-note">
                The results are on <a href="https://selfbench.dev">selfbench.dev</a>.
              </p>
            )}
          </div>
          <div className="dc-right">
            {b && r && (
              <div className="dc-graph">
                <div className="dc-result">
                  <strong>{r.cost}</strong>
                  <a href={b.source}>view on selfbench.dev →</a>
                  <strong>{r.accuracy}</strong>
                  {r.against && (
                    <p>
                      <i className="dc-leader" aria-hidden="true" />
                      compared to {r.against}
                    </p>
                  )}
                </div>
                <Plot benchmark={b} />
              </div>
            )}
          </div>
        </section>
      </main>

      <section className="dc-subs" aria-labelledby="dc-subs-title">
        <div className="dc-left">
          <h2 id="dc-subs-title">BYOK and Subscriptions</h2>
          <p className="dc-subs-lead">Mix several Claude and ChatGPT subscriptions with your API keys.</p>
          <p className="dc-subs-lead">Requests use each subscription until its limit, then the next, and can fall back to your keys once all are waiting to reset.</p>
          <p className="dc-subs-note">Included in the free Gateway plan.</p>
        </div>
        <div className="dc-right">
          <Tanks />
        </div>
      </section>

      <section className="dc-next">
        <i className="dc-joint" data-at="oss" aria-hidden="true" />
        <i className="dc-joint" data-at="start" aria-hidden="true" />
        <i className="dc-drop" data-at="oss" aria-hidden="true" />
        <i className="dc-drop" data-at="start" aria-hidden="true" />
        <i className="dc-joint" data-at="oss-in" aria-hidden="true" />
        <i className="dc-joint" data-at="start-in" aria-hidden="true" />
        <div className="dc-box dc-oss-box">
          <i className="dc-joint" data-at="out" aria-hidden="true" />
          <div className="dc-oss">
          <h3>Open Source Stack</h3>
          <ul>
            <li>
              <a href={LINKS.hf}>Routing Model</a>
              <span>open weights for the router</span>
            </li>
            <li>
              <a href={LINKS.router}>Router Framework</a>
              <span>one TypeScript endpoint for many models</span>
            </li>
            <li>
              <a href={LINKS.gateway}>Gateway</a>
              <span>the runtime behind our hosted router, to self-host</span>
            </li>
          </ul>
          </div>
          <Details
            rows={[
              {
                id: "providers",
                label: "Providers Supported",
                body: (
                  <>
                    <Names items={[...LABS, ...HOSTS]} />{" "}
                    <span className="dc-name">
                      <b className="dc-plus">+</b> <u>Custom providers on request</u>
                    </span>
                  </>
                ),
              },
              { id: "apis", label: "API Formats", body: <Names items={APIS} /> },
            ]}
          />
        </div>
      </section>

      <section className="dc-close">
        <i className="dc-joint" aria-hidden="true" />
        {/* The copyright and links sit before the buttons on one line and after them where they
            stack: a copy in each place, only one shown (home.css), so the order a keyboard or a
            screen reader takes is the order on screen. */}
        <footer className="dc-foot" data-at="wide">
          <FooterLinks />
        </footer>
        <div className="dc-buttons">
          <a className="dc-button" data-start="true" href={LINKS.app}>
            Start Routing →
          </a>
          <a className="dc-button" href={LINKS.docs}>
            Read the Docs
          </a>
          <a className="dc-button" href={LINKS.call}>
            Book a Call
          </a>
        </div>
        <footer className="dc-foot" data-at="narrow">
          <FooterLinks />
        </footer>
      </section>


    </div>
  );
}

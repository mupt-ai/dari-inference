import { type CSSProperties, Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import { BENCHMARKS, type Benchmark } from "../benchmarks/data";
import { settingName, settingOf } from "../benchmarks/format";
import { SiteFooter, SiteHeader } from "./Chrome";
import { Plot } from "./Plot";
import { Underlined } from "./Underlined";
import { Pulses } from "./Pulses";
import "./home.css";

/*
 * The dari.dev home page, in two halves. The headline shares its row with the install; the facts and details share theirs
 * with the chart; under a shorter rule, the open-source stack beside the ways to start; then a
 * footer.
 * Thin lines run down the middle of each half, from the top down to the facts and the chart.
 */

const LINKS = {
  app: "https://app.dari.dev/login",
  docs: "https://docs.dari.dev",
  call: "https://calendly.com/avyay-dari/30min",
  github: "https://github.com/mupt-ai/dari-router",
  hf: "https://huggingface.co/dari-ai/router-slm-v2",
  gateway: "https://docs.dari.dev/gateway/self-hosting",
  x: "https://x.com/daridotdev",
  selfbench: "https://selfbench.dev",
};

const LABS = ["OpenAI", "Anthropic", "DeepSeek", "Meta", "Z.ai", "xAI", "Moonshot AI"];
const HOSTS = ["Amazon Bedrock", "Microsoft Azure", "OpenRouter", "Vercel AI Gateway"];
const APIS = ["OpenAI Chat Completions", "OpenAI Responses", "Anthropic Messages"];

/**
 * The details rows. One opens at a time, and its list appears in the empty space under both rows
 * rather than between them, so the rows never move and nothing else on the page shifts.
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
      {rows.map((row) =>
        open === row.id ? (
          <p className="dc-panel" id={`dc-${row.id}`} key={row.id}>
            {row.body}
          </p>
        ) : null,
      )}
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
const SCRIPT_PATH = "/mupt-ai/dari-cli/main/install.sh";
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
  { id: "claude", name: "Claude Code", box: "0 0 24 24", fills: ["#D97757"], paths: ["M4.709 15.955l4.72-2.647.08-.23-.08-.128H9.2l-.79-.048-2.698-.073-2.339-.097-2.266-.122-.571-.121L0 11.784l.055-.352.48-.321.686.06 1.52.103 2.278.158 1.652.097 2.449.255h.389l.055-.157-.134-.098-.103-.097-2.358-1.596-2.552-1.688-1.336-.972-.724-.491-.364-.462-.158-1.008.656-.722.881.06.225.061.893.686 1.908 1.476 2.491 1.833.365.304.145-.103.019-.073-.164-.274-1.355-2.446-1.446-2.49-.644-1.032-.17-.619a2.97 2.97 0 01-.104-.729L6.283.134 6.696 0l.996.134.42.364.62 1.414 1.002 2.229 1.555 3.03.456.898.243.832.091.255h.158V9.01l.128-1.706.237-2.095.23-2.695.08-.76.376-.91.747-.492.584.28.48.685-.067.444-.286 1.851-.559 2.903-.364 1.942h.212l.243-.242.985-1.306 1.652-2.064.73-.82.85-.904.547-.431h1.033l.76 1.129-.34 1.166-1.064 1.347-.881 1.142-1.264 1.7-.79 1.36.073.11.188-.02 2.856-.606 1.543-.28 1.841-.315.833.388.091.395-.328.807-1.969.486-2.309.462-3.439.813-.042.03.049.061 1.549.146.662.036h1.622l3.02.225.79.522.474.638-.079.485-1.215.62-1.64-.389-3.829-.91-1.312-.329h-.182v.11l1.093 1.068 2.006 1.81 2.509 2.33.127.578-.322.455-.34-.049-2.205-1.657-.851-.747-1.926-1.62h-.128v.17l.444.649 2.345 3.521.122 1.08-.17.353-.608.213-.668-.122-1.374-1.925-1.415-2.167-1.143-1.943-.14.08-.674 7.254-.316.37-.729.28-.607-.461-.322-.747.322-1.476.389-1.924.315-1.53.286-1.9.17-.632-.012-.042-.14.018-1.434 1.967-2.18 2.945-1.726 1.845-.414.164-.717-.37.067-.662.401-.589 2.388-3.036 1.44-1.882.93-1.086-.006-.158h-.055L4.132 18.56l-1.13.146-.487-.456.061-.746.231-.243 1.908-1.312-.006.006z"] },
  { id: "codex", name: "Codex", box: "0 0 24 24", fills: ["url(#dc-codex)"], paths: ["M8.086.457a6.105 6.105 0 013.046-.415c1.333.153 2.521.72 3.564 1.7a.117.117 0 00.107.029c1.408-.346 2.762-.224 4.061.366l.063.03.154.076c1.357.703 2.33 1.77 2.918 3.198.278.679.418 1.388.421 2.126a5.655 5.655 0 01-.18 1.631.167.167 0 00.04.155 5.982 5.982 0 011.578 2.891c.385 1.901-.01 3.615-1.183 5.14l-.182.22a6.063 6.063 0 01-2.934 1.851.162.162 0 00-.108.102c-.255.736-.511 1.364-.987 1.992-1.199 1.582-2.962 2.462-4.948 2.451-1.583-.008-2.986-.587-4.21-1.736a.145.145 0 00-.14-.032c-.518.167-1.04.191-1.604.185a5.924 5.924 0 01-2.595-.622 6.058 6.058 0 01-2.146-1.781c-.203-.269-.404-.522-.551-.821a7.74 7.74 0 01-.495-1.283 6.11 6.11 0 01-.017-3.064.166.166 0 00.008-.074.115.115 0 00-.037-.064 5.958 5.958 0 01-1.38-2.202 5.196 5.196 0 01-.333-1.589 6.915 6.915 0 01.188-2.132c.45-1.484 1.309-2.648 2.577-3.493.282-.188.55-.334.802-.438.286-.12.573-.22.861-.304a.129.129 0 00.087-.087A6.016 6.016 0 015.635 2.31C6.315 1.464 7.132.846 8.086.457zm-.804 7.85a.848.848 0 00-1.473.842l1.694 2.965-1.688 2.848a.849.849 0 001.46.864l1.94-3.272a.849.849 0 00.007-.854l-1.94-3.393zm5.446 6.24a.849.849 0 000 1.695h4.848a.849.849 0 000-1.696h-4.848z"] },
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
 * A day on two subscriptions and a key, as the subscriptions section draws it. Times are hours
 * after the day starts (9 AM) out of nine. Requests run on Work until it reaches its limit, then
 * on Personal; once both are held they fall back to the key, and they return to Work when it
 * resets.
 */
const LANES = ["Claude Max · Work", "Claude Max · Personal", "Anthropic API Key"] as const;
const DAY = 9;
const LIMIT_WORK = 3;
const LIMIT_PERSONAL = 6;
const RESET_WORK = 7.5;
/** Lane height and the rail's place in it, in pixels. */
const LANE = 52;
const RAIL = 34;
const at = (hours: number) => (hours / DAY) * 100;
const rail = (lane: number) => lane * LANE + RAIL;
const HOURS = [
  { label: "9 AM", hours: 0 },
  { label: "12 PM", hours: 3 },
  { label: "3 PM", hours: 6 },
  { label: "6 PM", hours: 9 },
];

/** Where requests went over the day, drawn as one line across the lanes. */
function Rotation() {
  const route = [
    `M0 ${rail(0)}H${at(LIMIT_WORK)}V${rail(1)}`,
    `H${at(LIMIT_PERSONAL)}V${rail(2)}`,
    `H${at(RESET_WORK)}V${rail(0)}H100`,
  ].join("");
  // Held from its limit until its reset; Personal is still held at the end of the day.
  const held = [`M${at(LIMIT_WORK)} ${rail(0)}H${at(RESET_WORK)}`, `M${at(LIMIT_PERSONAL)} ${rail(1)}H100`].join("");
  const height = LANES.length * LANE;
  return (
    <figure className="dc-rotation">
      <div className="dc-lanes" style={{ height }}>
        {LANES.map((name, i) => (
          <p key={name} className="dc-lane" style={{ top: i * LANE }}>
            {name}
          </p>
        ))}
        <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" width="100%" height={height} aria-hidden="true">
          {LANES.map((name, i) => (
            <path key={name} className="dc-rail" d={`M0 ${rail(i)}H100`} />
          ))}
          <path className="dc-held" d={held} />
          <path className="dc-route" d={route} />
        </svg>
        <i className="dc-mark" style={{ left: `${at(LIMIT_WORK)}%`, top: rail(0) }}>limit</i>
        <i className="dc-mark" style={{ left: `${at(LIMIT_PERSONAL)}%`, top: rail(1) }}>limit</i>
        <i className="dc-mark" style={{ left: `${at(RESET_WORK)}%`, top: rail(0) }}>reset</i>
      </div>
      <div className="dc-hours" aria-hidden="true">
        {HOURS.map((h) => (
          <span key={h.label} style={{ left: `${at(h.hours)}%` }}>
            {h.label}
          </span>
        ))}
      </div>
      <figcaption>
        Where requests go over a day: one subscription until its limit, the next, then the key while both reset.
      </figcaption>
    </figure>
  );
}

/**
 * The repository picker: a row of cards that slides to bring the chosen one to the middle, with
 * its neighbours either side. It never ends: `pos` counts steps, so the row keeps going the way you
 * click, and the repository shown is `pos` wrapped to the list. Each card's place comes from its
 * distance to the middle, `--d`, so moving `pos` slides every card at once.
 */
function Wheel({ pos, onChange }: { pos: number; onChange: (pos: number) => void }) {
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
      aria-label="Repository"
      onKeyDown={(e) => {
        const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (!step) return;
        // The arrows turn the row; they don't scroll the page.
        e.preventDefault();
        onChange(pos + step);
      }}
    >
      {slots.map((k) => {
        const x = BENCHMARKS[mod(k, BENCHMARKS.length)];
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
            <img src={x.repo.avatar} width={28} height={28} alt="" />
            <span>
              {x.repo.fullName}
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

/** What Dari saved against the setting the benchmark compares it with, and how its accuracy compares. */
function result(b: Benchmark) {
  const dari = settingOf(b, b.dari);
  const other = settingOf(b, b.compareTo);
  const saved = (1 - dari.costPerTask / other.costPerTask) * 100;
  const points = dari.accuracy - other.accuracy;
  const accuracy =
    Math.abs(points) < 0.05 ? "at the same accuracy" : `with ${Math.abs(points).toFixed(1)} points ${points > 0 ? "higher" : "lower"} accuracy`;
  return { cost: `${saved.toFixed(0)}% lower cost per task`, accuracy, against: settingName(other) };
}

export default function Home() {
  const [pos, setPos] = useState(0);
  const b = BENCHMARKS[mod(pos, BENCHMARKS.length)];
  const r = result(b);

  return (
    <div className="dc">
      <SiteHeader home />

      <main className="dc-page">
        <Pulses />
        <section className="dc-hero">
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
          <article className="dc-left">
            <div className="dc-stack">
              <div className="dc-facts">
                <p>
                  <strong>Keep the harness you use</strong>
                  Drops in behind Claude Code, Codex, OpenCode, Pi and others as one endpoint.
                </p>
                <p>
                  <strong>Routing without overhead</strong>
                  Model selection runs in parallel with the current turn, so it stays out of your agent's way.
                </p>
                <p>
                  <strong>Cache-aware selection</strong>
                  Each provider's cache is factored into every decision, alongside the agent's context and benchmark scores.
                </p>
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
          </article>

          <div className="dc-right">
            <section className="dc-proof dc-cut" aria-labelledby="dc-proof-title">
              <h2 id="dc-proof-title">How the Router Performs on Real Coding Repositories</h2>
              <p className="dc-proof-note">Run on tasks built from each repository's own merged pull requests.</p>
              <Wheel pos={pos} onChange={setPos} />
              <div className="dc-graph">
                <div className="dc-result">
                  <strong>{r.cost}</strong>
                  <a href={b.source}>view on selfbench.dev →</a>
                  <strong>{r.accuracy}</strong>
                  <p>
                    <i className="dc-leader" aria-hidden="true" />
                    compared to {r.against}
                  </p>
                </div>
                <Plot benchmark={b} />
              </div>
            </section>
          </div>
        </div>
      </main>

      <section className="dc-subs" aria-labelledby="dc-subs-title">
        <div className="dc-left">
          <h2 id="dc-subs-title">Bring Your Own Keys and Subscriptions</h2>
          <p className="dc-subs-lead">Connect several Claude and ChatGPT subscriptions alongside your API keys, and mix them freely.</p>
          <p className="dc-subs-lead">
            Requests use one subscription until it reaches its limit, then the next. Once every subscription is waiting to reset, they can fall back to your keys.
          </p>
          <p className="dc-subs-note">Included in the free Gateway plan.</p>
        </div>
        <div className="dc-right">
          <Rotation />
        </div>
      </section>

      <section className="dc-next">
        <div className="dc-left">
        <div className="dc-oss">
          <h3>Open Source Stack</h3>
          <ul>
            <li>
              <a href={LINKS.hf}>Routing Model</a>
              <span>open weights for the router</span>
            </li>
            <li>
              <a href={LINKS.github}>Router Framework</a>
              <span>one TypeScript endpoint for many models</span>
            </li>
            <li>
              <a href={LINKS.gateway}>Gateway</a>
              <span>the runtime behind our hosted router, to self-host</span>
            </li>
          </ul>
        </div>
        </div>
        <div className="dc-right">
          <div className="dc-oss">
            <h3>Start Routing</h3>
            <div className="dc-buttons">
              <a className="dc-button" data-primary="true" href={LINKS.app}>
                Get Started →
              </a>
              <a className="dc-button" href={LINKS.docs}>
                Read the Docs
              </a>
              <a className="dc-button" href={LINKS.call}>
                Book a Call
              </a>
            </div>
          </div>
        </div>
      </section>

      <SiteFooter home />

    </div>
  );
}
